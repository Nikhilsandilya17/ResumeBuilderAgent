"""read_file implementation: validated, size-capped .txt/.md reading."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .errors import ErrorCode, ToolError
from .retry import RetriesExhausted, run_os_with_retry
from .validators import validate_file_path


@dataclass
class FileReadResult:
    path: str
    file_name: str
    encoding: str
    characters: int
    content: str
    attempts: int

    def to_dict(self) -> dict:
        return {"ok": True, **asdict(self)}


def read_text_file(raw_path: str) -> FileReadResult:
    path = validate_file_path(raw_path)
    try:
        data, attempts = run_os_with_retry(f"read_file({path.name})", path.read_bytes)
    except RetriesExhausted as exc:
        raise ToolError(
            ErrorCode.FILE_READ_FAILED,
            f"Could not read '{path.name}' due to a temporary system error: {exc.last_exception}",
            retryable=True,
            attempts=exc.attempts,
        ) from None
    except OSError as exc:
        raise ToolError(ErrorCode.FILE_READ_FAILED, f"Could not read '{path.name}': {exc.strerror or exc}") from None

    try:
        text, encoding = data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        text, encoding = data.decode("latin-1"), "latin-1"

    if not text.strip():
        raise ToolError(ErrorCode.EMPTY_FILE, f"'{path.name}' contains only whitespace.", attempts=attempts)

    return FileReadResult(
        path=str(path),
        file_name=path.name,
        encoding=encoding,
        characters=len(text),
        content=text,
        attempts=attempts,
    )
