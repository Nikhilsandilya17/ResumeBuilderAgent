# Resume Builder Agent — Plan

## Problem
User types "Build me a resume with …" in Copilot chat (VS Code). A Copilot custom agent gathers info from:
1. chat text (read directly by the LLM — no tool),
2. attached files (`read_file` tool, .txt/.md),
3. public URLs the user provides (`web_search` tool = fetch + extract text),
then calls the engine to write a Markdown resume. Future: more output formats.

## Architecture
```
Copilot Chat ──► Custom agent (.github/agents/resume-builder.agent.md)
                   │  tools restricted to the MCP server below
                   ▼
   MCP server (stdio, Python 3.11, FastMCP) — configured in .vscode/mcp.json
                   │
                   ▼
   resume_builder_engine (pure Python: models, readers, fetcher, renderers)
```
- LLM reasoning/extraction = Copilot chat model. MCP server is deterministic, no API keys.
- Keyword web search intentionally NOT included (wrong-person / unverified data risk); only user-supplied URLs are fetched.

## Project layout
```
pyproject.toml                 # requires-python ">=3.11,<3.12"; deps: mcp, httpx, beautifulsoup4, pydantic, tenacity; script entry
.python-version                # 3.11
config/blocked_domains.txt     # user-editable crawl blocklist (subdomains included)
.vscode/mcp.json               # "resume-builder" stdio server -> uv run resume-builder-mcp
.github/agents/resume-builder.agent.md   # agent persona + strict tool-routing rules
src/resume_builder/
  __init__.py
  server.py                    # FastMCP: read_file, web_search, generate_resume (+ list_formats)
  engine/
    validators.py              # URL/scheme/blocked-domain/private-IP + file checks; error codes
    retry.py                   # tenacity retry policies (HTTP transient, OSError-once)
    errors.py                  # ToolError envelope {ok, error_code, message, retryable, attempts}
    models.py                  # Pydantic ResumeData (contact, summary, experience, education, skills, projects, certs, links)
    file_reader.py             # .txt/.md only; size cap; path validation
    web_fetcher.py             # httpx GET, http/https only, block private/localhost IPs (SSRF), timeout, size cap, bs4 text extraction
    renderers/
      base.py                  # Renderer protocol + registry (format -> renderer) for future PDF/DOCX
      markdown.py              # ResumeData -> Markdown
    builder.py                 # validate data, pick renderer, write ./output/resumes/<slug-name>_resume.md
README.md                      # setup + usage
main.py                        # replaced with thin entry (or removed) — PyCharm sample is dropped
```

## Tool contracts (descriptions written to steer correct selection)
| Tool | When to call | When NOT to call |
|---|---|---|
| `read_file(path)` | User attached/referenced a local .txt/.md file | Info is already in chat text; URLs |
| `web_search(url)` | User provided an explicit http(s) URL | No URL given; never invent/guess URLs |
| `generate_resume(data: ResumeData, format="markdown")` | After all sources gathered & merged; exactly once per resume (again only on user-requested edits) | Before reading all provided files/URLs |

Typed Pydantic input for `generate_resume` → MCP JSON schema forces structured, validated args.

## Tool input validations
All validation lives in `engine/validators.py`. Failures return a structured error `{ok: false, error_code, message}`, not an exception, so the agent can relay the message to the user word for word.

**`web_search(url)`, checked in this order before any network call:**
1. **Malformed URL** (`INVALID_URL`): the URL is empty, has spaces or control characters, cannot be parsed, has no host, or is longer than 2048 characters. Only `http` and `https` are allowed (`UNSUPPORTED_SCHEME` for `ftp:`, `file:`, `javascript:`, `data:` and similar). URLs with no scheme, like `www.x.com`, are normalized to `https://`.
2. **Blocked domain** (`BLOCKED_DOMAIN`): checked against `config/blocked_domains.txt`, which you edit, with one domain per line and `#` comments. A listed domain also blocks its subdomains, so `linkedin.com` blocks `www.linkedin.com`. You can add more through the `RESUME_BUILDER_BLOCKED_DOMAINS` environment variable (comma-separated). Message to the user: *"Crawling `<domain>` is not permitted by this system. Please paste the relevant content into chat or attach it as a file instead."*
   - Seeded defaults: `linkedin.com`, `facebook.com`, `instagram.com`, `x.com`, `twitter.com`. These sites forbid scraping in their terms or need a login. Edit the list as needed.
3. **Internal or private targets** (`BLOCKED_HOST`, always on and not configurable): `localhost`, loopback, private, link-local and reserved IPs, and cloud metadata endpoints like `169.254.169.254`. The hostname is resolved first so a DNS name that points to a private IP is also blocked.
4. **Fetch-time checks:** a 10s timeout, at most 3 redirects, and steps 1–3 run again on every redirect target so a redirect can't reach a blocked domain. Only `text/html` and `text/plain` content is accepted (`UNSUPPORTED_CONTENT`). The response is capped at 2 MB, and errors are returned as `FETCH_FAILED` with the HTTP status.

**`read_file(path)`:**
- `FILE_NOT_FOUND`: the file doesn't exist or isn't a regular file.
- `UNSUPPORTED_FILE_TYPE`: the extension is not `.txt` or `.md`.
- `FILE_TOO_LARGE`: the file is over 1 MB.
- `EMPTY_FILE`: the file has no content.
- The file is decoded as UTF-8 first, then latin-1 as a fallback.

**`generate_resume(data, format)`:**
- Pydantic validation: `full_name` is required, emails must be valid, and dates must be well-formed.
- `UNSUPPORTED_FORMAT` if the format is not in the renderer registry.
- The output filename is slugified so it can't escape `./output/resumes/`.

## Retry policy
Retries happen at two levels, and each level has a clear limit so nothing loops forever.

**1. Inside the engine (`engine/retry.py`, using the `tenacity` library), automatic and not visible to the LLM:**
- **`web_search` HTTP fetch:** retries on connect or read timeouts, connection resets, `429`, and `502/503/504`.
  - Exponential backoff with jitter: 0.5s, then 1s, then 2s, with a cap of 5s per wait.
  - At most 3 attempts in total, and the whole call gives up after 20s.
  - A `Retry-After` header on a `429` or `503` is followed, up to the cap.
- **Never retried** because a retry cannot help: validation failures (`INVALID_URL`, `UNSUPPORTED_SCHEME`, `BLOCKED_DOMAIN`, `BLOCKED_HOST`), other `4xx` responses (`404`, `403`, `401`), `UNSUPPORTED_CONTENT`, and responses that are too large.
- **`read_file`:** retries once on a transient `OSError` such as `EAGAIN` or a busy file. Never retried: `FILE_NOT_FOUND`, wrong type, too large.
- **`generate_resume` write:** retries once on a transient `OSError` while writing the file. Pydantic or format errors are never retried.
- **Settings:** `RESUME_BUILDER_MAX_RETRIES` (default 3) and `RESUME_BUILDER_HTTP_TIMEOUT` (default 10s) environment variables.
- Every retry attempt is logged to stderr (`attempt n/N, reason, wait`). stdout is kept free for the MCP stdio protocol.

**2. At the agent level, set in the prompt and driven by the error response:**
- Every error response now includes `retryable: bool` and `attempts: int`, for example `{ok:false, error_code:"FETCH_FAILED", retryable:true, attempts:3, message:"..."}`.
- **Agent rules:**
  - If `retryable` is true, the agent may call the same tool again with the same arguments once.
  - If it still fails, the agent tells the user and carries on with the sources it does have.
  - If `retryable` is false, the agent never retries. It explains the problem and asks the user for the content another way.
  - The agent never changes the URL or path to get around an error.
  - One failed source does not block the whole resume. The agent tells the user which source was skipped.

**Agent prompt rule:** when a tool returns `BLOCKED_DOMAIN`, `BLOCKED_HOST` or `INVALID_URL`, the agent tells the user why and asks for the content another way. It never retries with a changed URL, such as a mirror or cache, to get around the block.

**Not included on purpose:** keyword web search. It would only add guessed results that may belong to someone else, so the agent only reads URLs the user gives it.

## Agent prompt (tool-routing guardrails)
- Step 1: classify inputs: chat text / file paths / URLs.
- Step 2: for EVERY file → `read_file`; for EVERY URL → `web_search`. Chat text → no tool.
- Step 3: merge into ResumeData; never fabricate; if name or any experience/education missing, ask the user before generating.
- Step 4: call `generate_resume` exactly once; report output path.
- Explicit negative rules + few-shot examples (chat-only, file, URL, mixed) so it neither skips nor misuses tools.
- `tools:` frontmatter limited to the resume-builder MCP tools (no generic edit/terminal) so the agent can't bypass the engine.

## Todos
1. setup-project — pyproject (3.11, deps, entry point), .python-version, uv venv/sync, clean main.py, .gitignore
2. engine-models — ResumeData models
3. engine-validators — validators.py (URL format/scheme, blocked domains from config/blocked_domains.txt + env, private-IP/SSRF, file checks), structured error codes
4. engine-retry — retry.py (tenacity: HTTP transient + Retry-After, OSError-once), retryable/attempts in error envelope, env config, stderr logging
5. engine-readers — file_reader + web_fetcher (uses validators + retry; redirect re-validation, size/content-type caps)
6. engine-renderers — renderer registry + markdown renderer + builder (output path)
7. mcp-server — FastMCP server exposing tools with routing-focused descriptions
8. vscode-config — .vscode/mcp.json + .github/agents/resume-builder.agent.md (routing rules, retry/blocked-domain behavior, few-shot examples)
9. docs — README
10. verify — smoke-test MCP client: list tools, call each, confirm .md written; malformed URL, blocked domain (incl. subdomain + redirect), localhost, bad file type return the right error_code; retry against local stub server: 503-then-200 succeeds, persistent 503 → retryable=true attempts=3, 404/blocked → attempts=1 retryable=false

## Notes
- No pytest suite (per user); verification via a smoke script run, not committed.
- `.venv` exists (likely another Python) — will recreate with `uv` on 3.11.
- `output/` added to .gitignore.

## Implementation notes (deviations found while building)
- `mcp` resolved to 2.x, where `FastMCP` is renamed `MCPServer` (`mcp.server.mcpserver`); same decorator API.
- `generate_resume` takes `resume` + `output_format`; `resume` uses `SkipValidation[ResumeData]` so the schema is still exposed but invalid data returns an `INVALID_RESUME_DATA` envelope instead of a protocol error.
- Added `truststore`: HTTPS uses the OS trust store, so corporate TLS-inspecting proxies work. TLS/certificate errors are never retried.
- Added `list_formats` tool and extra codes `HOST_NOT_FOUND`, `TOO_MANY_REDIRECTS`, `RESPONSE_TOO_LARGE`, `FILE_READ_FAILED`, `WRITE_FAILED`, `INTERNAL_ERROR`.
- Known limitation: DNS is resolved for validation and again by httpx at connect time (DNS-rebinding window); acceptable for a local, single-user tool.
