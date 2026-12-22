"""Runtime settings, read from environment variables on every call so edits apply without restart."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BLOCKED_DOMAINS_FILE = PROJECT_ROOT / "config" / "blocked_domains.txt"

MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 3
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_EXTRACTED_CHARS = 50_000
MAX_EXTRACTED_LINKS = 50
MAX_FILE_BYTES = 1 * 1024 * 1024
ALLOWED_FILE_SUFFIXES = (".txt", ".md")
ALLOWED_CONTENT_TYPES = ("text/html", "text/plain", "application/xhtml+xml")

RETRY_BUDGET_SECONDS = 20.0
RETRY_INITIAL_WAIT = 0.5
RETRY_MAX_WAIT = 5.0
USER_AGENT = "ResumeBuilderAgent/0.1 (+https://github.com/Nikhilsandilya17/Test)"


def _env_number(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r; using default %s", name, raw, default)
        return default
    return min(max(value, minimum), maximum)


@dataclass(frozen=True)
class Settings:
    max_retries: int
    http_timeout: float
    output_dir: Path
    blocked_domains_file: Path
    extra_blocked_domains: tuple[str, ...]


def get_settings() -> Settings:
    extra = os.environ.get("RESUME_BUILDER_BLOCKED_DOMAINS", "")
    return Settings(
        max_retries=int(_env_number("RESUME_BUILDER_MAX_RETRIES", 3, 1, 10)),
        http_timeout=_env_number("RESUME_BUILDER_HTTP_TIMEOUT", 10.0, 1.0, 60.0),
        output_dir=Path(os.environ.get("RESUME_BUILDER_OUTPUT_DIR", "output/resumes")).expanduser(),
        blocked_domains_file=Path(
            os.environ.get("RESUME_BUILDER_BLOCKED_DOMAINS_FILE", str(DEFAULT_BLOCKED_DOMAINS_FILE))
        ).expanduser(),
        extra_blocked_domains=tuple(d.strip() for d in extra.split(",") if d.strip()),
    )
