from datetime import datetime

from fastapi import HTTPException, status

from app.models import AppointmentStatus, WaitlistEntry, WaitlistStatus
from app.schemas import AppointmentRead, WaitlistCreate, WaitlistRead
from app.services.appointments import _as_naive, appointment_to_read, create_appointment
from app.store import appointments, coaches, next_id, students, waitlist


WAITLIST_NOTIFY_TIMEOUT_MINUTES = 30


def waitlist_entry_to_read(entry: WaitlistEntry) -> WaitlistRead:
    student = students[entry.student_id]
    coach = coaches[entry.coach_id]
    position = _calculate_position(entry)
    return WaitlistRead(
        id=entry.id,
        student_id=student.id,
        student_name=student.name,
        coach_id=coach.id,
        coach_name=coach.name,
        start_time=entry.start_time,
        end_time=entry.end_time,
        status=entry.status,
        position=position,
        created_at=entry.created_at,
        notified_at=entry.notified_at,
        confirmed_at=entry.confirmed_at,
        cancelled_at=entry.cancelled_at,
    )


def _calculate_position(entry: WaitlistEntry) -> int:
    if entry.status not in (WaitlistStatus.waiting, WaitlistStatus.notified):
        return 0
    same_slot_waiting = [
        e
        for e in waitlist.values()
        if e.coach_id == entry.coach_id
        and e.start_time == entry.start_time
        and e.end_time == entry.end_time
        and e.status in (WaitlistStatus.waiting, WaitlistStatus.notified)
    ]
    same_slot_waiting.sort(key=lambda e: e.created_at)
    for idx, e in enumerate(same_slot_waiting, start=1):
        if e.id == entry.id:
            return idx
    return 0


def list_waitlist(
    student_id: int | None = None,
    coach_id: int | None = None,
    status_filter: WaitlistStatus | None = None,
) -> list[WaitlistRead]:
    entries = sorted(waitlist.values(), key=lambda item: item.created_at)
    if student_id is not None:
        entries = [e for e in entries if e.student_id == student_id]
    if coach_id is not None:
        entries = [e for e in entries if e.coach_id == coach_id]
    if status_filter:
        entries = [e for e in entries if e.status == status_filter]
    return [waitlist_entry_to_read(entry) for entry in entries]


def join_waitlist(payload: WaitlistCreate) -> WaitlistRead:
    if payload.student_id not in students:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Student not found")
    if payload.coach_id not in coaches or not coaches[payload.coach_id].active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Active coach not found")

    start_time = _as_naive(payload.start_time)
    end_time = _as_naive(payload.end_time)

    if start_time <= datetime.now():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot join waitlist for a past time slot")

    has_conflict = any(
        item.status == AppointmentStatus.booked
        and item.student_id == payload.student_id
        and start_time < item.end_time
        and end_time > item.start_time
        for item in appointments.values()
    )
    if has_conflict:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Student already has a booking overlapping with this time slot",
        )

    already_waiting = any(
        e.student_id == payload.student_id
        and e.coach_id == payload.coach_id
        and e.start_time == start_time
        and e.end_time == end_time
        and e.status in (WaitlistStatus.waiting, WaitlistStatus.notified)
        for e in waitlist.values()
    )
    if already_waiting:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Student is already on the waitlist for this time slot",
        )

    entry = WaitlistEntry(
        id=next_id("waitlist"),
        student_id=payload.student_id,
        coach_id=payload.coach_id,
        start_time=start_time,
        end_time=end_time,
        created_at=datetime.now(),
    )
    waitlist[entry.id] = entry
    return waitlist_entry_to_read(entry)


def cancel_waitlist_entry(entry_id: int) -> WaitlistRead:
    entry = waitlist.get(entry_id)
    if not entry:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Waitlist entry not found")
    if entry.status in (WaitlistStatus.cancelled, WaitlistStatus.confirmed, WaitlistStatus.expired):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Waitlist entry is not cancellable in current status")

    entry.status = WaitlistStatus.cancelled
    entry.cancelled_at = datetime.now()
    waitlist[entry.id] = entry
    return waitlist_entry_to_read(entry)


def confirm_waitlist_entry(entry_id: int) -> AppointmentRead:
    entry = waitlist.get(entry_id)
    if not entry:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Waitlist entry not found")
    if entry.status == WaitlistStatus.expired:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Waitlist entry has expired")
    if entry.status != WaitlistStatus.notified:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Waitlist entry is not available for confirmation",
        )

    has_conflict = any(
        item.status == AppointmentStatus.booked
        and item.coach_id == entry.coach_id
        and entry.start_time < item.end_time
        and entry.end_time > item.start_time
        for item in appointments.values()
    )
    if has_conflict:
        _expire_entry(entry)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Time slot is no longer available",
        )

    from app.schemas import AppointmentCreate

    appointment_payload = AppointmentCreate(
        student_id=entry.student_id,
        coach_id=entry.coach_id,
        start_time=entry.start_time,
        end_time=entry.end_time,
    )
    appointment = create_appointment(appointment_payload)

    entry.status = WaitlistStatus.confirmed
    entry.confirmed_at = datetime.now()
    waitlist[entry.id] = entry

    return appointment


def _expire_entry(entry: WaitlistEntry) -> None:
    entry.status = WaitlistStatus.expired
    waitlist[entry.id] = entry


def process_waitlist_for_slot(coach_id: int, start_time: datetime, end_time: datetime) -> WaitlistRead | None:
    start_time = _as_naive(start_time)
    end_time = _as_naive(end_time)

    waiting_entries = [
        e
        for e in waitlist.values()
        if e.coach_id == coach_id
        and e.start_time == start_time
        and e.end_time == end_time
        and e.status == WaitlistStatus.waiting
    ]
    waiting_entries.sort(key=lambda e: e.created_at)

    if not waiting_entries:
        return None

    next_entry = waiting_entries[0]
    next_entry.status = WaitlistStatus.notified
    next_entry.notified_at = datetime.now()
    waitlist[next_entry.id] = next_entry

    return waitlist_entry_to_read(next_entry)
