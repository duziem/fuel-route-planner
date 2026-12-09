from typing import Any

from rest_framework.response import Response


def error_response(
    status: int, code: str, message: str, details: dict[str, Any] | None = None
) -> Response:
    """Build the error envelope shared by every API endpoint."""
    body = {"error": {"code": code, "message": message, "details": details or {}}}
    return Response(body, status=status, headers={"Cache-Control": "no-store"})
