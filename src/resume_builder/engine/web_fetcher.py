"""web_search implementation: fetch a user-supplied public URL and extract readable text.

Redirects are followed manually so every hop is re-validated (blocked domains, private hosts).
"""

from __future__ import annotations

import re
import ssl
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx
import truststore
from bs4 import BeautifulSoup

from .config import (
    ALLOWED_CONTENT_TYPES,
    MAX_EXTRACTED_CHARS,
    MAX_EXTRACTED_LINKS,
    MAX_REDIRECTS,
    MAX_RESPONSE_BYTES,
    USER_AGENT,
    get_settings,
)
from .errors import ErrorCode, ToolError
from .retry import (
    RETRYABLE_STATUS,
    RetriesExhausted,
    TransientHTTPError,
    is_tls_error,
    parse_retry_after,
    run_http_with_retry,
)
from .validators import validate_url

_REDIRECT_STATUS = frozenset({301, 302, 303, 307, 308})
_NOISE_TAGS = ("script", "style", "noscript", "svg", "template", "iframe", "canvas", "form", "head")


@dataclass
class _RawResponse:
    url: str
    status: int
    headers: httpx.Headers
    body: bytes = b""


@dataclass
class FetchResult:
    url: str
    final_url: str
    title: str | None
    content_type: str
    characters: int
    truncated: bool
    text: str
    links: list[dict[str, str]] = field(default_factory=list)
    attempts: int = 1

    def to_dict(self) -> dict:
        return {"ok": True, **asdict(self)}


def _media_type(headers: httpx.Headers) -> str:
    return headers.get("content-type", "").split(";", 1)[0].strip().lower()


async def _get_once(client: httpx.AsyncClient, url: str) -> _RawResponse:
    async with client.stream("GET", url) as resp:
        status = resp.status_code
        if status in _REDIRECT_STATUS:
            return _RawResponse(url, status, resp.headers)
        if status in RETRYABLE_STATUS:
            raise TransientHTTPError(status, parse_retry_after(resp.headers.get("retry-after")))
        if status >= 400:
            raise ToolError(
                ErrorCode.FETCH_FAILED,
                f"The page returned HTTP {status} ({resp.reason_phrase or 'error'}). "
                + ("It may require login or block automated access. " if status in (401, 403) else "")
                + "Please paste the content into chat instead.",
                details={"http_status": status, "url": url},
            )

        media = _media_type(resp.headers)
        if media not in ALLOWED_CONTENT_TYPES:
            raise ToolError(
                ErrorCode.UNSUPPORTED_CONTENT,
                f"The URL returned '{media or 'unknown'}' content; only HTML or plain-text pages can be read. "
                "For PDFs/documents, download them and paste the text or attach a .txt/.md file.",
                details={"content_type": media, "url": url},
            )

        declared = resp.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise _too_large(url)
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.aiter_bytes():
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise _too_large(url)
            chunks.append(chunk)
        return _RawResponse(url, status, resp.headers, b"".join(chunks))


def _too_large(url: str) -> ToolError:
    return ToolError(
        ErrorCode.RESPONSE_TOO_LARGE,
        f"The page is larger than {MAX_RESPONSE_BYTES // 1024 // 1024} MB and was not downloaded.",
        details={"url": url},
    )


def _clean_text(text: str) -> str:
    lines = (re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines())
    return re.sub(r"\n{2,}", "\n", "\n".join(lines)).strip()


def _extract(raw: _RawResponse) -> tuple[str | None, str, list[dict[str, str]]]:
    media = _media_type(raw.headers)
    if media == "text/plain":
        charset = httpx.Response(200, headers=raw.headers).charset_encoding or "utf-8"
        try:
            body = raw.body.decode(charset, errors="replace")
        except LookupError:
            body = raw.body.decode("utf-8", errors="replace")
        return None, _clean_text(body), []

    soup = BeautifulSoup(raw.body, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else None

    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = urljoin(raw.url, a["href"])
        if urlsplit(href).scheme in ("http", "https") and href not in seen:
            seen.add(href)
            links.append({"text": a.get_text(" ", strip=True)[:100], "url": href})
            if len(links) >= MAX_EXTRACTED_LINKS:
                break

    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    return title, _clean_text(root.get_text("\n")), links


async def fetch_url(raw_url: str) -> FetchResult:
    original = await validate_url(raw_url)
    settings = get_settings()
    total_attempts = 0
    current = original

    async with httpx.AsyncClient(
        # OS trust store, so corporate TLS-inspecting proxies with a locally trusted root CA work.
        verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        follow_redirects=False,
        timeout=httpx.Timeout(settings.http_timeout),
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"},
    ) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            try:
                raw, attempts = await run_http_with_retry(f"web_search({current})", lambda: _get_once(client, current))
            except RetriesExhausted as exc:
                total_attempts += exc.attempts
                raise _exhausted_error(current, exc, total_attempts) from None
            except ToolError as exc:
                exc.attempts = total_attempts + 1
                raise
            except httpx.HTTPError as exc:
                reason = (
                    "the site's TLS/SSL certificate could not be verified"
                    if is_tls_error(exc)
                    else f"{exc.__class__.__name__}: {exc}"
                )
                raise ToolError(
                    ErrorCode.FETCH_FAILED,
                    f"Could not fetch the page: {reason}. Please paste the content into chat instead.",
                    attempts=total_attempts + 1,
                    details={"url": current},
                ) from None
            total_attempts += attempts

            if raw.status not in _REDIRECT_STATUS:
                title, text, links = _extract(raw)
                truncated = len(text) > MAX_EXTRACTED_CHARS
                if not text:
                    raise ToolError(
                        ErrorCode.UNSUPPORTED_CONTENT,
                        "The page has no readable text (it may be rendered by JavaScript). "
                        "Please paste the content into chat instead.",
                        attempts=total_attempts,
                    )
                return FetchResult(
                    url=original,
                    final_url=current,
                    title=title,
                    content_type=_media_type(raw.headers),
                    characters=len(text),
                    truncated=truncated,
                    text=text[:MAX_EXTRACTED_CHARS],
                    links=links,
                    attempts=total_attempts,
                )

            location = raw.headers.get("location")
            if not location:
                raise ToolError(
                    ErrorCode.FETCH_FAILED,
                    f"The page sent a redirect (HTTP {raw.status}) without a target.",
                    attempts=total_attempts,
                )
            try:
                current = await validate_url(urljoin(current, location), via_redirect_from=current)
            except ToolError as exc:
                exc.attempts = total_attempts
                raise

    raise ToolError(
        ErrorCode.TOO_MANY_REDIRECTS,
        f"The page redirected more than {MAX_REDIRECTS} times.",
        attempts=total_attempts,
    )


def _exhausted_error(url: str, exc: RetriesExhausted, attempts: int) -> ToolError:
    last = exc.last_exception
    if isinstance(last, TransientHTTPError):
        reason = f"the server kept responding with HTTP {last.status}"
        details = {"http_status": last.status, "url": url}
    elif isinstance(last, httpx.TimeoutException):
        reason = "the request timed out"
        details = {"url": url}
    else:
        reason = f"a network error occurred ({last.__class__.__name__})"
        details = {"url": url}
    return ToolError(
        ErrorCode.FETCH_FAILED,
        f"Could not fetch the page after {attempts} attempt(s): {reason}. The site may be temporarily unavailable.",
        retryable=True,
        attempts=attempts,
        details=details,
    )
