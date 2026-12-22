# Resume Builder Agent

A GitHub Copilot custom agent that builds a resume from:

1. **Chat text**: whatever you type; the model reads it directly (no tool).
2. **Attached files**: `.txt` / `.md`, read by the `read_file` tool.
3. **Public links**: your portfolio, GitHub, or blog, fetched by the `web_search` tool.

…then writes `output/resumes/<name>_resume.md` through the `generate_resume` tool.

```
Copilot Chat ──► "resume-builder" custom agent (.github/agents/resume-builder.agent.md)
                    │ tools restricted to the MCP server
                    ▼
       MCP server, stdio (src/resume_builder/server.py, configured in .vscode/mcp.json)
                    │
                    ▼
       resume_builder_engine (src/resume_builder/engine): validation, retries, fetching, rendering
```

The Copilot chat model does all reasoning and extraction. The MCP server is deterministic and needs no API keys.

## Setup

Requires Python 3.11 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync            # creates .venv on Python 3.11 and installs the resume-builder-mcp entry point
```

Open the folder in VS Code. `.vscode/mcp.json` registers the `resume-builder` server; start it from the MCP view or the
**Start** code lens in `mcp.json` if prompted. Trust the server when VS Code asks.

## Usage

In Copilot Chat, pick the **resume-builder** agent from the agent dropdown, then for example:

- `Build me a resume. I'm Priya Shah, backend engineer at Acme since Jan 2021 (Go, Kafka)…`
- `Build my resume from this file` + attach `cv.md`
- `Use https://priya.dev and my notes in notes.txt to build my resume`

The agent reports the saved path, for example `output/resumes/priya_shah_resume.md`.

## Tools

| Tool | Purpose |
|---|---|
| `read_file(path)` | Read a local `.txt`/`.md` file (≤ 1 MB). |
| `web_search(url)` | Fetch one user-provided public `http(s)` page and return its text and links. It does not search by keyword. |
| `generate_resume(resume, output_format="markdown")` | Validate the structured `ResumeData` and write the file. |
| `list_formats()` | List the supported output formats. |

Each tool returns either `{"ok": true, ...}` or
`{"ok": false, "error_code", "message", "retryable", "attempts"}`.

### Validations

- **URLs:** malformed or too-long URLs return `INVALID_URL`. Non-http(s) schemes return `UNSUPPORTED_SCHEME`. A bare domain like `github.com/x` is treated as `https://`.
- **Blocked domains** (`BLOCKED_DOMAIN`): edit [config/blocked_domains.txt](config/blocked_domains.txt) or set
  `RESUME_BUILDER_BLOCKED_DOMAINS=a.com,b.org`. Subdomains are blocked too. The agent tells the user the site can't be crawled and asks them to paste the content instead.
- **Internal hosts** (`BLOCKED_HOST`): localhost, private, link-local and metadata IPs are always blocked, including DNS names that resolve to them.
- **Fetch limits:** at most 3 redirects, and every redirect target is checked again. Content must be HTML or plain text, and the response is capped at 2 MB.
- **Files:** `FILE_NOT_FOUND`, `UNSUPPORTED_FILE_TYPE`, `FILE_TOO_LARGE`, `EMPTY_FILE`.
- **Resume data:** `INVALID_RESUME_DATA` covers a missing name, bad email, bad dates, or a start date after the end date. `UNSUPPORTED_FORMAT` means the output format isn't available.

### Retries

- **Engine (automatic):** HTTP calls retry on timeouts, network errors, `429` and `502/503/504`. Waits grow exponentially with jitter, `Retry-After` is honoured, and there are at most `RESUME_BUILDER_MAX_RETRIES` attempts within a 20s budget. File reads and writes retry once on transient OS errors. Validation errors and other `4xx` responses are never retried.
- **Agent:** may repeat an identical call once, only when `retryable` is true. It never changes a URL to get around a block, and it continues with the remaining sources if one fails.

Retry attempts are logged to stderr, which appears in VS Code's MCP server output.

## Configuration (environment variables, set in `.vscode/mcp.json`)

| Variable | Default |
|---|---|
| `RESUME_BUILDER_OUTPUT_DIR` | `output/resumes` |
| `RESUME_BUILDER_MAX_RETRIES` | `3` (1–10) |
| `RESUME_BUILDER_HTTP_TIMEOUT` | `10` seconds |
| `RESUME_BUILDER_BLOCKED_DOMAINS` | empty (adds to `config/blocked_domains.txt`) |
| `RESUME_BUILDER_BLOCKED_DOMAINS_FILE` | `config/blocked_domains.txt` |

## Adding output formats

Implement the `Renderer` protocol in `src/resume_builder/engine/renderers/` (set `format_name`, `file_extension`, `description`, and `render(data) -> str | bytes`), call `register(...)`, and import the module in `renderers/__init__.py`. `generate_resume` and `list_formats` pick it up automatically.

## Run the server manually

```bash
.venv/bin/resume-builder-mcp      # or: uv run resume-builder-mcp / python main.py
```
