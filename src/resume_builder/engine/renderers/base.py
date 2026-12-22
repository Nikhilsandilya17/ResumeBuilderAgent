"""Renderer registry. Add a new output format by implementing ``Renderer`` and calling ``register``."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..errors import ErrorCode, ToolError
from ..models import ResumeData


@runtime_checkable
class Renderer(Protocol):
    format_name: str
    file_extension: str
    description: str

    def render(self, data: ResumeData) -> str | bytes: ...


_REGISTRY: dict[str, Renderer] = {}


def register(renderer: Renderer) -> Renderer:
    _REGISTRY[renderer.format_name.lower()] = renderer
    return renderer


def get_renderer(format_name: str) -> Renderer:
    key = (format_name or "").strip().lower()
    aliases = {"md": "markdown"}
    renderer = _REGISTRY.get(aliases.get(key, key))
    if renderer is None:
        raise ToolError(
            ErrorCode.UNSUPPORTED_FORMAT,
            f"Output format '{format_name}' is not supported yet. Available: {', '.join(available_formats())}.",
        )
    return renderer


def available_formats() -> list[str]:
    return sorted(_REGISTRY)


def describe_formats() -> list[dict[str, str]]:
    return [
        {"format": r.format_name, "extension": r.file_extension, "description": r.description}
        for _, r in sorted(_REGISTRY.items())
    ]
