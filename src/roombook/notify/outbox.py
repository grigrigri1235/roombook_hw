"""Read the outbox. Tests and GET /outbox use this."""

from __future__ import annotations

from roombook.core import clock
from roombook.core.errors import NotFound
from roombook.core.models import Mail
from roombook.core.registry import App
from roombook.storage.repos import outbox as repo


def list_mail(app: App, *, to: str | None = None, template: str | None = None, booking_id: str | None = None) -> list[Mail]:
    """Matching mails in creation order."""
    return repo.find(app.db, to=to, template=template, booking_id=booking_id)


def mark_sent(app: App, mail_id: str) -> Mail:
    """Record that a delivery tool picked the mail up (sent_at = now, kept if already set).
    NotFound for an unknown id. Nothing is delivered here."""
    with app.db.tx():
        if repo.get(app.db, mail_id) is None:
            raise NotFound(f"no mail {mail_id}")
        repo.mark_sent(app.db, mail_id, clock.now())
        mail = repo.get(app.db, mail_id)
    assert mail is not None
    return mail
