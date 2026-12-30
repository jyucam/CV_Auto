from datetime import UTC, datetime


def expired(deadline: str | None) -> bool:
    if not deadline:
        return False
    try:
        if len(deadline) == 10:
            return datetime.fromisoformat(deadline).date() < datetime.now(UTC).date()
        parsed = datetime.fromisoformat(deadline)
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)) < datetime.now(UTC)
    except ValueError:
        return False
