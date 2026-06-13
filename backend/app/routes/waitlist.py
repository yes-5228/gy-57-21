from fastapi import APIRouter

from app.models import WaitlistStatus
from app.schemas import AppointmentRead, WaitlistCreate, WaitlistRead
from app.services.waitlist import (
    cancel_waitlist_entry,
    confirm_waitlist_entry,
    join_waitlist,
    list_waitlist,
)

router = APIRouter()


@router.get("", response_model=list[WaitlistRead])
def get_waitlist(
    student_id: int | None = None,
    coach_id: int | None = None,
    status: WaitlistStatus | None = None,
) -> list[WaitlistRead]:
    return list_waitlist(student_id=student_id, coach_id=coach_id, status_filter=status)


@router.post("", response_model=WaitlistRead, status_code=201)
def add_to_waitlist(payload: WaitlistCreate) -> WaitlistRead:
    return join_waitlist(payload)


@router.post("/{entry_id}/cancel", response_model=WaitlistRead)
def cancel(entry_id: int) -> WaitlistRead:
    return cancel_waitlist_entry(entry_id)


@router.post("/{entry_id}/confirm", response_model=AppointmentRead)
def confirm(entry_id: int) -> AppointmentRead:
    return confirm_waitlist_entry(entry_id)
