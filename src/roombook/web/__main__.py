"""python -m roombook.web : serve on config server.host:port with wsgiref."""

from __future__ import annotations

import argparse
import logging
import threading
from wsgiref.simple_server import WSGIRequestHandler, make_server

from roombook.core.clock import SystemClock
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.web.app import create_app

log = logging.getLogger("roombook.web")


class _QuietHandler(WSGIRequestHandler):
    """wsgiref logs every request to stderr; send it to logging instead."""

    def log_message(self, format: str, *args: object) -> None:
        log.info("%s %s", self.address_string(), format % args)


def ticker(app: App, stop: threading.Event, seconds: float) -> None:
    """Run app.tick() every `seconds` until `stop` is set. A failing tick is logged, never fatal."""
    while not stop.wait(seconds):
        try:
            app.tick()
        except Exception:
            log.exception("tick failed")


def seed_if_empty(app: App) -> None:
    """--seed: load seed/seed.json once; a db that already has bookings is left alone."""
    from roombook import seed
    from roombook.bookings import lifecycle

    if lifecycle.list_bookings(app):
        log.info("db already has bookings; not seeding (delete the db file to start over)")
        return
    loaded = seed.load(app)
    log.info("seeded %s", loaded["bookings"])
    for key, (user, token) in loaded["users"].items():
        log.info("seed login %-6s %-7s %s  token %s", key, user.role, user.email, token)


def main(argv: list[str] | None = None) -> None:
    """create_app(config db.path, SystemClock(), FakeGateway()); a daemon thread calls
    app.tick() every server.tick_seconds; wsgiref.simple_server.make_server(...).serve_forever()."""
    parser = argparse.ArgumentParser(prog="python -m roombook.web")
    parser.add_argument("--seed", action="store_true", help="fill an empty db with rooms, users and bookings from seed/")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from roombook.core.config import load_config

    cfg = load_config()
    db_path = cfg.path("db.path")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    app = create_app(db_path, SystemClock(), FakeGateway())
    if args.seed:
        seed_if_empty(app)
    stop = threading.Event()
    threading.Thread(target=ticker, args=(app, stop, float(cfg.get("server.tick_seconds"))), daemon=True).start()
    host, port = str(cfg.get("server.host")), int(cfg.get("server.port"))
    with make_server(host, port, app, handler_class=_QuietHandler) as server:
        log.info("roombook on http://%s:%s", host, port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            log.info("stopping")
        finally:
            stop.set()
            app.close()


if __name__ == "__main__":
    main()
