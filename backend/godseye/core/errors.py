import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")


def _body(request: Request, code: str, message: str, details: Any = None) -> dict:
    error = {
        "code": code,
        "message": message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if details is not None:
        error["details"] = details
    return {"error": error}


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(request: Request, exc: ApiError):
        return JSONResponse(
            _body(request, exc.code, exc.message), status_code=exc.status, headers=exc.headers
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            _body(request, "http_error", str(exc.detail)),
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        # Drop 'input' and 'ctx': they echo what was sent, including passwords.
        details = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(
            _body(request, "validation_error", "Invalid request", jsonable_encoder(details)),
            status_code=422,
        )

    @app.exception_handler(IntegrityError)
    async def _integrity(request: Request, exc: IntegrityError):
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        log.info("integrity error", extra={"constraint": constraint})
        return JSONResponse(
            _body(request, "conflict", "Conflicts with an existing record"), status_code=409
        )

    @app.exception_handler(DataError)
    async def _data(request: Request, exc: DataError):
        # For example a zero character in a name, or a number that is out of range.
        return JSONResponse(
            _body(request, "invalid_value", "A value cannot be stored"), status_code=422
        )

    @app.exception_handler(OperationalError)
    async def _database(request: Request, exc: OperationalError):
        log.error("database unavailable", extra={"reason": type(exc.orig).__name__})
        return JSONResponse(
            _body(request, "database_unavailable", "The database is not reachable. Try again soon"),
            status_code=503,
        )

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.error("unhandled error", exc_info=exc)
        return JSONResponse(_body(request, "internal_error", "Internal error"), status_code=500)
