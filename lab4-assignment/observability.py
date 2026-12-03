import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

BASE_DIR = Path(__file__).resolve().parent


def get_or_create_request_id(request: Request) -> str:
    header_id = request.headers.get("X-Request-ID")
    if header_id and header_id.strip():
        return header_id.strip()
    return str(uuid.uuid4())


def write_json_log(log_file: str, payload: dict[str, Any]) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    line = json.dumps(record, ensure_ascii=False)
    print(line, flush=True)

    log_path = BASE_DIR / log_file
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def log_retry(
    log_file: str,
    service_name: str,
    request_id: str,
    attempt: int,
    reason: str,
) -> None:
    write_json_log(
        log_file,
        {
            "event": "retry",
            "service": service_name,
            "request_id": request_id,
            "attempt": attempt,
            "reason": reason,
        },
    )


def error_response(
    status_code: int,
    request_id: str,
    error_code: str,
    message: str,
    details: Optional[List[str]] = None,
) -> JSONResponse:
    body = {
        "request_id": request_id,
        "error_code": error_code,
        "message": message,
        "details": details if details is not None else [],
    }
    return JSONResponse(
        status_code=status_code,
        content=body,
        headers={"X-Request-ID": request_id},
    )


class RequestObservabilityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, service_name: str, log_file: str):
        super().__init__(app)
        self.service_name = service_name
        self.log_file = log_file

    async def dispatch(self, request: Request, call_next):
        request_id = get_or_create_request_id(request)
        request.state.request_id = request_id
        start_perf = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start_perf) * 1000, 2)
            write_json_log(
                self.log_file,
                {
                    "event": "request_completed",
                    "service": self.service_name,
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": 500,
                    "duration_ms": duration_ms,
                    "error": str(exc),
                },
            )
            return error_response(
                status_code=500,
                request_id=request_id,
                error_code="INTERNAL_ERROR",
                message="Unhandled service error",
                details=[str(exc)],
            )

        duration_ms = round((time.perf_counter() - start_perf) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        write_json_log(
            self.log_file,
            {
                "event": "request_completed",
                "service": self.service_name,
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response