"""Structured tool errors. Tools return ``ToolError.to_dict()`` instead of raising, so the agent
can relay ``message`` to the user and decide on retries using ``retryable``."""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    # web_search
    INVALID_URL = "INVALID_URL"
    UNSUPPORTED_SCHEME = "UNSUPPORTED_SCHEME"
    BLOCKED_DOMAIN = "BLOCKED_DOMAIN"
    BLOCKED_HOST = "BLOCKED_HOST"
    HOST_NOT_FOUND = "HOST_NOT_FOUND"
    TOO_MANY_REDIRECTS = "TOO_MANY_REDIRECTS"
    UNSUPPORTED_CONTENT = "UNSUPPORTED_CONTENT"
    RESPONSE_TOO_LARGE = "RESPONSE_TOO_LARGE"
    FETCH_FAILED = "FETCH_FAILED"
    # read_file
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    EMPTY_FILE = "EMPTY_FILE"
    FILE_READ_FAILED = "FILE_READ_FAILED"
    # generate_resume
    INVALID_RESUME_DATA = "INVALID_RESUME_DATA"
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    WRITE_FAILED = "WRITE_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ToolError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool = False,
        attempts: int = 1,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.attempts = attempts
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "error_code": str(self.code),
            "message": self.message,
            "retryable": self.retryable,
            "attempts": self.attempts,
        }
        if self.details:
            result["details"] = self.details
        return result
