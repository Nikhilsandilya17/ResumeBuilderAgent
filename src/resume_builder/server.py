"""MCP server (stdio) exposing the resume_builder_engine to Copilot.

Tool descriptions are deliberately explicit about WHEN and WHEN NOT to call each tool, because the
calling model chooses tools from these descriptions.
"""

from __future__ import annotations

import logging
import sys
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field, SkipValidation, ValidationError

from .engine import (
    ErrorCode,
    ResumeData,
    ToolError,
    available_formats,
    build_resume,
    describe_formats,
    fetch_url,
    read_text_file,
)

logger = logging.getLogger("resume_builder")

INSTRUCTIONS = """\
Resume builder tools. Workflow:
1. Text the user typed in chat needs NO tool - read it directly.
2. For EVERY local file the user attached or referenced, call `read_file` once with its path.
3. For EVERY http(s) link the user explicitly provided, call `web_search` once with that exact URL.
   Never invent, guess or modify URLs.
4. Merge all gathered facts (never fabricate), then call `generate_resume` once.
Every tool returns {"ok": true, ...} or {"ok": false, "error_code", "message", "retryable", "attempts"}.
On ok=false: relay `message` to the user. Retry the identical call at most once, and only if retryable=true.
"""

mcp = MCPServer(name="resume-builder", instructions=INSTRUCTIONS, version="0.1.0")


def _envelope(fn, *args: Any) -> dict[str, Any]:
    try:
        return fn(*args).to_dict()
    except ToolError as exc:
        logger.info("%s -> %s", fn.__name__, exc.code)
        return exc.to_dict()
    except ValidationError as exc:
        return _invalid_resume(exc)
    except Exception as exc:  # never crash the server on one bad call
        logger.exception("Unexpected error in %s", fn.__name__)
        return ToolError(ErrorCode.INTERNAL_ERROR, f"Unexpected error: {exc}").to_dict()


def _invalid_resume(exc: ValidationError) -> dict[str, Any]:
    problems = [
        f"{'.'.join(str(p) for p in err['loc']) or 'resume'}: {err['msg']}" for err in exc.errors()[:15]
    ]
    return ToolError(
        ErrorCode.INVALID_RESUME_DATA,
        "The resume data is invalid. Fix these fields (ask the user if the information is missing) "
        "and call generate_resume again: " + "; ".join(problems),
        details={"problems": problems},
    ).to_dict()


@mcp.tool(
    name="read_file",
    title="Read attached resume file",
    description=(
        "Read the text of a LOCAL .txt or .md file that the user attached or referenced by path "
        "(e.g. an old resume, notes, or a profile export).\n"
        "CALL when: the user's message includes an attached file or a local file path. Call once per file.\n"
        "DO NOT call for: information typed directly in chat (read it yourself), web links/URLs "
        "(use web_search), or files the user did not provide. Never guess file paths.\n"
        "Only .txt and .md files up to 1 MB are supported; other types return UNSUPPORTED_FILE_TYPE.\n"
        "Returns {ok, path, content, ...} or an error envelope {ok:false, error_code, message, retryable}."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
)
def read_file(
    path: Annotated[str, Field(description="Absolute path (preferred) or workspace-relative path of the file.")],
) -> dict[str, Any]:
    return _envelope(read_text_file, path)


@mcp.tool(
    name="web_search",
    title="Read a public web page",
    description=(
        "Fetch ONE public web page whose URL the user explicitly provided (portfolio, personal site, "
        "GitHub profile, blog, project page) and return its readable text and links.\n"
        "CALL when: the user's message contains an http(s) link / domain they want included. Call once per URL, "
        "passing the URL exactly as the user gave it.\n"
        "DO NOT call: when no URL was given; to search for the person by name; with URLs you guessed, "
        "constructed or found inside another page unless the user asked; for local files (use read_file).\n"
        "This is NOT a keyword search engine. Some domains are blocked by policy (error BLOCKED_DOMAIN) - "
        "tell the user and ask them to paste the content instead; never try mirrors or alternative URLs.\n"
        "Returns {ok, final_url, title, text, links, ...} or {ok:false, error_code, message, retryable}."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True),
)
async def web_search(
    url: Annotated[str, Field(description="The exact http(s) URL the user provided.")],
) -> dict[str, Any]:
    try:
        return (await fetch_url(url)).to_dict()
    except ToolError as exc:
        logger.info("web_search -> %s", exc.code)
        return exc.to_dict()
    except Exception as exc:
        logger.exception("Unexpected error in web_search")
        return ToolError(ErrorCode.INTERNAL_ERROR, f"Unexpected error: {exc}").to_dict()


@mcp.tool(
    name="generate_resume",
    title="Generate the resume file",
    description=(
        "Render the final resume from structured data and save it to ./output/resumes/<name>_resume.<ext>.\n"
        "CALL when: you have read ALL sources the user provided (chat text, every read_file and web_search "
        "result) and merged them into `resume`. Call exactly once per resume; call again only if the user "
        "asks for changes (the file is overwritten).\n"
        "DO NOT call: before every provided file/URL has been processed; if contact.full_name is unknown "
        "(ask the user first). Never invent employers, dates, degrees, metrics or contact details - "
        "omit what is unknown.\n"
        f"`output_format` currently supports: {', '.join(available_formats())}.\n"
        "Returns {ok, path, format, preview} or {ok:false, error_code, message}. On INVALID_RESUME_DATA, "
        "fix the listed fields and call again."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
)
def generate_resume(
    # SkipValidation keeps ResumeData's JSON schema for the model but validates inside the tool,
    # so bad input comes back as an INVALID_RESUME_DATA envelope instead of a protocol error.
    resume: Annotated[
        SkipValidation[ResumeData], Field(description="All resume content merged from every source.")
    ],
    output_format: Annotated[str, Field(description="Output format, e.g. 'markdown'.")] = "markdown",
) -> dict[str, Any]:
    def _build(raw: Any, fmt: str):
        data = raw if isinstance(raw, ResumeData) else ResumeData.model_validate(raw)
        return build_resume(data, fmt)

    _build.__name__ = "generate_resume"
    return _envelope(_build, resume, output_format)


@mcp.tool(
    name="list_formats",
    title="List resume output formats",
    description="List the output formats generate_resume supports. Call only if the user asks for a "
    "non-markdown format or asks which formats exist.",
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
)
def list_formats() -> dict[str, Any]:
    return {"ok": True, "formats": describe_formats()}


def main() -> None:
    # stdout carries the MCP stdio protocol, so all logging goes to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    mcp.run("stdio")


if __name__ == "__main__":
    main()
