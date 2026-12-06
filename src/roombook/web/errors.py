"""Exception -> Response. Body: {"error": {"code": ..., "message": ...}}."""

from __future__ import annotations

from roombook.core.errors import RoombookError
from roombook.core.registry import Response


def to_response(exc: RoombookError) -> Response:
    return Response(exc.status, {"error": {"code": exc.code, "message": str(exc)}})
