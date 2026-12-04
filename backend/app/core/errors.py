"""Makes every error response look the same: {"detail": "what went wrong"}."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422: says which field is wrong and why, but never repeats what the user sent."""
    problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
    return JSONResponse({"detail": "; ".join(problems)}, status_code=422)


async def server_error(request: Request, exc: Exception) -> JSONResponse:
    """500: the real error still goes to the server log, not to the user."""
    return JSONResponse({"detail": "Something went wrong on the server"}, status_code=500)


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, invalid_input)
    app.add_exception_handler(Exception, server_error)
