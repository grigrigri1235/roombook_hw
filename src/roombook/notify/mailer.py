"""send(): put one mail in the outbox. No network, ever: delivery is out of scope."""

from __future__ import annotations

from roombook.core import clock, ids
from roombook.core.errors import ValidationError
from roombook.core.models import Mail
from roombook.core.registry import App
from roombook.notify import templates
from roombook.storage.repos import outbox as repo


def send(
    app: App,
    *,
    to: str,
    template: str,
    booking_id: str | None = None,
    subject: str | None = None,
    body: str | None = None,
    **fields: object,
) -> Mail:
    """Insert one mail into the outbox (inside the caller's tx).
    Core templates: subject/body None -> templates.render(template, **fields).
    Plugins: pass subject= and body= (each str.format(**fields)); `template` is then only
    the label stored on the mail (e.g. "waitlist.offer"), not looked up in TEMPLATE_NAMES.
    subject and body go together: both or neither (ValidationError otherwise). Put user text
    (names, room titles) in **fields, never pre-interpolated into subject/body: a brace in
    it would break str.format."""
    if (subject is None) != (body is None):
        raise ValidationError("subject and body go together: pass both or neither")
    if not to or "@" not in to:
        raise ValidationError(f"bad recipient {to!r}")
    fields = {"booking_id": booking_id, **fields}  # templates may mention the booking
    if subject is None or body is None:
        try:
            subject, body = templates.render(template, **fields)
        except KeyError as exc:
            raise ValidationError(f"cannot render mail template {template!r}: {exc}") from None
    else:
        try:
            subject, body = subject.format(**fields), body.format(**fields)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValidationError(f"cannot format mail {template!r}: {exc!r}") from None
    with app.db.tx():
        mail = Mail(ids.new_id(app.db, "mail"), to, subject, body, template, booking_id, clock.now(), None)
        return repo.insert(app.db, mail)
