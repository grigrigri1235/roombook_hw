"""notify.outbox filters and mark_sent."""

from __future__ import annotations

import pytest

from roombook.core.errors import NotFound
from roombook.core.registry import App
from roombook.notify import mailer, outbox


def put(app: App, to: str, template: str, booking_id: str | None = None) -> str:
    return mailer.send(app, to=to, template=template, booking_id=booking_id, subject="s", body="b").id


def test_list_mail_filters_and_order(app: App) -> None:
    a = put(app, "a@x.example", "t1", "bk_1")
    b = put(app, "b@x.example", "t1", "bk_2")
    c = put(app, "a@x.example", "t2", "bk_1")
    ids = lambda **f: [m.id for m in outbox.list_mail(app, **f)]  # noqa: E731
    assert ids() == [a, b, c]
    assert ids(to="a@x.example") == [a, c]
    assert ids(template="t1") == [a, b]
    assert ids(booking_id="bk_1") == [a, c]
    assert ids(to="a@x.example", template="t2", booking_id="bk_1") == [c]
    assert ids(to="nobody@x.example") == []


def test_mark_sent_sets_time_once(app: App) -> None:
    mid = put(app, "a@x.example", "t")
    first = outbox.mark_sent(app, mid)
    assert first.sent_at == app.clock.now()
    app.clock.advance(hours=1)
    assert outbox.mark_sent(app, mid).sent_at == first.sent_at


def test_mark_sent_unknown_id(app: App) -> None:
    with pytest.raises(NotFound):
        outbox.mark_sent(app, "m_999999")
