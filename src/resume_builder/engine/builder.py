"""generate_resume implementation: render ResumeData and write it under the output directory."""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import get_settings
from .errors import ErrorCode, ToolError
from .models import ResumeData
from .renderers import get_renderer
from .retry import RetriesExhausted, run_os_with_retry


@dataclass
class BuildResult:
    path: str
    format: str
    bytes_written: int
    attempts: int
    preview: str

    def to_dict(self) -> dict:
        return {"ok": True, **asdict(self)}


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")
    return slug[:60] or "resume"


def _atomic_write(target: Path, payload: bytes) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp_", suffix=target.suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return len(payload)


def build_resume(data: ResumeData, output_format: str = "markdown") -> BuildResult:
    renderer = get_renderer(output_format)
    rendered = renderer.render(data)
    payload = rendered.encode("utf-8") if isinstance(rendered, str) else rendered

    output_dir = get_settings().output_dir.resolve()
    target = (output_dir / f"{slugify(data.contact.full_name)}_resume.{renderer.file_extension}").resolve()
    if target.parent != output_dir:
        raise ToolError(ErrorCode.WRITE_FAILED, "Refusing to write outside the output directory.")

    try:
        written, attempts = run_os_with_retry(f"generate_resume({target.name})", lambda: _atomic_write(target, payload))
    except RetriesExhausted as exc:
        raise ToolError(
            ErrorCode.WRITE_FAILED,
            f"Could not write {target} due to a temporary system error: {exc.last_exception}",
            retryable=True,
            attempts=exc.attempts,
        ) from None
    except OSError as exc:
        raise ToolError(ErrorCode.WRITE_FAILED, f"Could not write {target}: {exc.strerror or exc}") from None

    preview = rendered if isinstance(rendered, str) else f"<{written} bytes of {renderer.format_name}>"
    return BuildResult(
        path=str(target),
        format=renderer.format_name,
        bytes_written=written,
        attempts=attempts,
        preview=preview[:1500],
    )
