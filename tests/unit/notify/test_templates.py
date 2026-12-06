"""notify.templates and notify.mailer: rendering, plugin mails, validation."""

from __future__ import annotations

import pytest

from roombook.core.errors import ValidationError
from roombook.core.registry import App
from roombook.notify import mailer, outbox, templates

BOOKING = {
    "booking_id": "bk_000001",
    "user_name": "Dana", "room": "Lab", "when": "02/03/2026 09:00-10:00",
    "price": "10.00 ILS", "next_step": "Pay soon.", "deadline": "02/03/2026 07:15",
    "reason_line": "", "refund_line": "", "amount": "10.00 ILS",
}
DIGEST = {"day": "01/03/2026", "total": 2, "by_status": "  held: 2", "revenue": "0.00 ILS", "no_shows": "none"}


@pytest.mark.parametrize("name", templates.TEMPLATE_NAMES)
def test_every_core_template_renders(name: str) -> None:
    subject, body = templates.render(name, **(DIGEST if name == "staff_digest" else BOOKING))
    assert subject and body and "{" not in subject + body


def test_render_subjects_name_the_booking() -> None:
    assert templates.render("booking_confirmed", **BOOKING)[0] == "Booking bk_000001 confirmed"
    assert templates.render("staff_digest", **DIGEST)[0] == "Daily report 01/03/2026"


def test_render_unknown_template_or_missing_field_is_key_error() -> None:
    with pytest.raises(KeyError):
        templates.render("nope")
    with pytest.raises(KeyError):
        templates.render("booking_confirmed", user_name="x")


def test_send_core_template_stores_mail(app: App) -> None:
    mail = mailer.send(app, to="a@campus.example", template="booking_expired", booking_id="bk_000001",
                       **{k: v for k, v in BOOKING.items() if k != "booking_id"})
    assert mail.id == "m_000001" and mail.sent_at is None
    assert mail.created_at == app.clock.now()
    assert mail.subject == "Booking bk_000001 expired" and mail.template == "booking_expired"
    assert outbox.list_mail(app) == [mail]


def test_send_plugin_mail_formats_subject_and_body_from_fields(app: App) -> None:
    mail = mailer.send(
        app, to="a@campus.example", template="waitlist.offer", booking_id="bk_9",
        subject="Slot {room} free", body="Hi {user_name}, take it.", room="A101", user_name="{evil}",
    )
    assert (mail.subject, mail.body, mail.template) == ("Slot A101 free", "Hi {evil}, take it.", "waitlist.offer")


def test_send_plugin_label_is_not_looked_up(app: App) -> None:
    assert mailer.send(app, to="a@campus.example", template="booking_created", subject="s", body="b").subject == "s"


@pytest.mark.parametrize("kw", [{"subject": "only"}, {"body": "only"}])
def test_subject_and_body_go_together(app: App, kw: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        mailer.send(app, to="a@campus.example", template="x.y", **kw)
    assert outbox.list_mail(app) == []


def test_send_bad_input_raises_validation_error(app: App) -> None:
    with pytest.raises(ValidationError):
        mailer.send(app, to="not-an-address", template="booking_expired", **BOOKING)
    with pytest.raises(ValidationError):
        mailer.send(app, to="a@campus.example", template="no_such_template")
    with pytest.raises(ValidationError):
        mailer.send(app, to="a@campus.example", template="booking_expired", user_name="x")
    with pytest.raises(ValidationError):
        mailer.send(app, to="a@campus.example", template="p.q", subject="{missing}", body="b")
    assert outbox.list_mail(app) == []


def test_send_rolls_back_with_the_callers_tx(app: App) -> None:
    with pytest.raises(RuntimeError), app.db.tx():
        mailer.send(app, to="a@campus.example", template="p.q", subject="s", body="b")
        raise RuntimeError("boom")
    assert outbox.list_mail(app) == []
    # ids are not used up by the rollback
    assert mailer.send(app, to="a@campus.example", template="p.q", subject="s", body="b").id == "m_000001"
