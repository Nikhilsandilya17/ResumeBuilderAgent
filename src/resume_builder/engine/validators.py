"""Input validation for the tools. Every failure raises ``ToolError`` with a user-facing message.

URL checks run in this order: malformed URL, scheme, blocked domain, then internal/private host.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from .config import ALLOWED_FILE_SUFFIXES, MAX_FILE_BYTES, MAX_URL_LENGTH, get_settings
from .errors import ErrorCode, ToolError

logger = logging.getLogger(__name__)

_SCHEME_PREFIX = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")
_OPAQUE_SCHEMES = {"javascript", "data", "mailto", "file", "about", "vbscript", "tel", "blob", "ftp", "ws", "wss"}
_HOST_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_ALWAYS_BLOCKED_HOSTNAMES = {"localhost", "metadata", "metadata.google.internal", "instance-data"}


# --------------------------------------------------------------------------- URLs


def validate_url_format(raw: str | None) -> str:
    """Return a normalised http(s) URL or raise INVALID_URL / UNSUPPORTED_SCHEME."""
    if raw is None or not str(raw).strip():
        raise ToolError(ErrorCode.INVALID_URL, "No URL was provided.")
    url = str(raw).strip()
    if len(url) > MAX_URL_LENGTH:
        raise ToolError(ErrorCode.INVALID_URL, f"The URL is longer than {MAX_URL_LENGTH} characters.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ToolError(ErrorCode.INVALID_URL, f"The URL {url!r} contains spaces or control characters.")

    if "://" not in url:
        prefix = _SCHEME_PREFIX.match(url)
        if prefix and prefix.group(1).lower() in _OPAQUE_SCHEMES:
            raise _unsupported_scheme(prefix.group(1))
        url = "https://" + url.lstrip("/")

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise _unsupported_scheme(scheme)
    if parts.username is not None or parts.password is not None:
        raise ToolError(ErrorCode.INVALID_URL, "URLs containing credentials (user:password@) are not allowed.")
    try:
        parts.port
    except ValueError:
        raise ToolError(ErrorCode.INVALID_URL, f"The URL {url!r} has an invalid port.") from None

    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise ToolError(ErrorCode.INVALID_URL, f"The URL {url!r} has no host name.")
    if not _is_valid_host(host):
        raise ToolError(ErrorCode.INVALID_URL, f"{host!r} is not a valid domain name or IP address.")

    return urlunsplit((scheme, parts.netloc, parts.path or "/", parts.query, ""))


def _unsupported_scheme(scheme: str) -> ToolError:
    return ToolError(
        ErrorCode.UNSUPPORTED_SCHEME,
        f"'{scheme}:' links are not supported. Only public http:// or https:// web pages can be read.",
    )


def _is_valid_host(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return False
    labels = ascii_host.split(".")
    if not all(_HOST_LABEL.match(label) for label in labels):
        return False
    # Rejects numeric look-alikes such as "999.1.1.1" or "2130706433" that are not real IPs.
    return not labels[-1].isdigit()


def load_blocked_domains() -> set[str]:
    settings = get_settings()
    entries: list[str] = list(settings.extra_blocked_domains)
    try:
        entries += settings.blocked_domains_file.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        logger.warning("Blocked-domains file not found: %s", settings.blocked_domains_file)

    domains: set[str] = set()
    for line in entries:
        entry = line.split("#", 1)[0].strip().lower()
        if not entry:
            continue
        if "://" in entry:
            entry = urlsplit(entry).hostname or ""
        entry = entry.lstrip("*.").rstrip(".").split("/", 1)[0]
        if entry:
            domains.add(entry)
    return domains


def find_blocked_domain(host: str) -> str | None:
    host = host.lower().rstrip(".")
    for domain in load_blocked_domains():
        if host == domain or host.endswith("." + domain):
            return domain
    return None


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def ensure_public_host(host: str) -> None:
    """Raise BLOCKED_HOST if ``host`` is, or resolves to, a local/private/reserved address."""
    host = host.lower().rstrip(".")
    blocked_msg = (
        f"'{host}' points to a local, private or internal network address. "
        "This tool only reads public internet pages."
    )
    if host in _ALWAYS_BLOCKED_HOSTNAMES or host.endswith(".localhost") or host.endswith(".internal"):
        raise ToolError(ErrorCode.BLOCKED_HOST, blocked_msg)

    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise ToolError(
                ErrorCode.HOST_NOT_FOUND,
                f"The website '{host}' could not be found. Please check the URL for typos.",
            ) from None
        addresses = [ipaddress.ip_address(info[4][0].split("%", 1)[0]) for info in infos]

    if not addresses or not all(_ip_is_public(ip) for ip in addresses):
        raise ToolError(ErrorCode.BLOCKED_HOST, blocked_msg)


async def validate_url(raw: str | None, *, via_redirect_from: str | None = None) -> str:
    url = validate_url_format(raw)
    host = urlsplit(url).hostname or ""
    if domain := find_blocked_domain(host):
        hop = f" (the page redirected there from {via_redirect_from})" if via_redirect_from else ""
        raise ToolError(
            ErrorCode.BLOCKED_DOMAIN,
            f"Crawling '{domain}' is not permitted by this system{hop}. "
            "Please paste the relevant content into chat or attach it as a .txt/.md file instead.",
            details={"domain": domain, "url": url},
        )
    await ensure_public_host(host)
    return url


# --------------------------------------------------------------------------- files


def validate_file_path(raw: str | None) -> Path:
    if raw is None or not str(raw).strip():
        raise ToolError(ErrorCode.FILE_NOT_FOUND, "No file path was provided.")
    text = str(raw).strip().strip("'\"")
    if text.lower().startswith("file://"):
        text = unquote(urlsplit(text).path)

    path = Path(text).expanduser().resolve()
    if not path.exists():
        raise ToolError(ErrorCode.FILE_NOT_FOUND, f"File not found: {path}")
    if not path.is_file():
        raise ToolError(ErrorCode.FILE_NOT_FOUND, f"Not a regular file: {path}")
    if path.suffix.lower() not in ALLOWED_FILE_SUFFIXES:
        raise ToolError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            f"'{path.name}' has an unsupported file type ({path.suffix or 'no extension'}). Only "
            f"{', '.join(ALLOWED_FILE_SUFFIXES)} files can be read. "
            "Please paste the content into chat or convert the file to .txt/.md.",
        )
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ToolError(
            ErrorCode.FILE_TOO_LARGE,
            f"'{path.name}' is {size / 1024 / 1024:.1f} MB; the limit is {MAX_FILE_BYTES // 1024 // 1024} MB.",
        )
    if size == 0:
        raise ToolError(ErrorCode.EMPTY_FILE, f"'{path.name}' is empty.")
    return path
