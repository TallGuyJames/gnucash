"""One error type for the whole API, and how it becomes an HTTP response."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

log = logging.getLogger("gncweb")

STATUS = {
    "invalid": 422,
    "not_found": 404,
    "stale": 409,
    "conflict": 409,
    "read_only": 403,
    "engine": 500,
    "unavailable": 503,
    # Raised by the API itself, never by the worker.
    "unauthenticated": 401,
    "no_access": 403,
    "forbidden": 403,
    "too_large": 413,
    "internal": 500,
}


class ApiError(Exception):
    """`unknown` is true when a write was sent and nobody can say whether it was saved."""

    def __init__(self, code: str, message: str, field: str | None = None, *, unknown: bool = False):
        super().__init__(message)
        self.code = code if code in STATUS else "engine"
        self.message = message
        self.field = field
        self.unknown = unknown

    @property
    def status(self) -> int:
        return STATUS[self.code]


def error_response(error: ApiError) -> JSONResponse:
    body = {"code": error.code, "message": error.message, "field": error.field}
    return JSONResponse({"error": body}, status_code=error.status)


HTTP_ERRORS = {
    400: ("invalid", "The request could not be read."),
    404: ("not_found", "There is nothing at this address."),
    405: ("invalid", "This address does not support that action."),
    413: ("too_large", "The request is too large."),
}


PLAIN = {
    "missing": "This field is required.",
    "extra_forbidden": "This field is not recognised.",
    "json_invalid": "The request is not valid JSON.",
    "string_type": "This must be text. Send amounts as text too, such as \"60.00\".",
    "string_pattern_mismatch": "This is not in the expected format.",
    "string_unicode": "This contains characters that cannot be saved.",
}


def _plain(error: dict) -> str:
    if error["type"] == "value_error":
        return str(error["ctx"]["error"])
    return PLAIN.get(error["type"]) or error["msg"].rstrip(".") + "."


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        if exc.status >= 500:
            log.error("%s: %s", exc.code, exc.message)
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        first = exc.errors()[0]
        # The first part of loc says where (body, query, path); the rest is the field.
        field = ".".join(str(part) for part in first["loc"][1:]) or None
        if first["type"] == "json_invalid":
            field = None
        return error_response(ApiError("invalid", _plain(first), field))

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        code, message = HTTP_ERRORS.get(exc.status_code, ("internal", "Something went wrong."))
        response = error_response(ApiError(code, message))
        response.status_code = exc.status_code
        return response
