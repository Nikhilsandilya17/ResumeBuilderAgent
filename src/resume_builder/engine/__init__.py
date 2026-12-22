"""resume_builder_engine: deterministic logic behind the MCP tools (no LLM calls here)."""

from .builder import BuildResult, build_resume
from .errors import ErrorCode, ToolError
from .file_reader import FileReadResult, read_text_file
from .models import ResumeData
from .renderers import available_formats, describe_formats
from .web_fetcher import FetchResult, fetch_url

__all__ = [
    "BuildResult",
    "ErrorCode",
    "FetchResult",
    "FileReadResult",
    "ResumeData",
    "ToolError",
    "available_formats",
    "build_resume",
    "describe_formats",
    "fetch_url",
    "read_text_file",
]
