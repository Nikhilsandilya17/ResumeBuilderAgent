"""ResumeData -> Markdown."""

from __future__ import annotations

from ..models import Education, Experience, Project, ResumeData
from .base import register


def _one_line(value: str | None) -> str:
    return " ".join((value or "").split())


def _date_range(start: str | None, end: str | None) -> str:
    if start and end:
        return f"{start} – {end}"
    return start or end or ""


def _meta(*parts: str | None) -> str:
    text = " · ".join(_one_line(p) for p in parts if p and p.strip())
    return f"*{text}*" if text else ""


def _bullets(items: list[str]) -> list[str]:
    return [f"- {_one_line(i)}" for i in items if i.strip()]


def _link(label: str, url: str) -> str:
    return f"[{_one_line(label)}]({url.strip()})"


class MarkdownRenderer:
    format_name = "markdown"
    file_extension = "md"
    description = "GitHub-flavoured Markdown resume (.md)"

    def render(self, data: ResumeData) -> str:
        c = data.contact
        out: list[str] = [f"# {_one_line(c.full_name)}"]
        if c.headline:
            out.append(f"**{_one_line(c.headline)}**")
        contact_bits = [str(c.email) if c.email else None, c.phone, c.location]
        contact_bits += [_link(link.label, link.url) for link in c.links]
        if line := " · ".join(_one_line(b) if not b.startswith("[") else b for b in contact_bits if b):
            out += ["", line]

        if data.summary:
            out += ["", "## Summary", "", data.summary.strip()]

        if data.experience:
            out += ["", "## Experience"]
            for e in data.experience:
                out += self._experience(e)

        if data.projects:
            out += ["", "## Projects"]
            for p in data.projects:
                out += self._project(p)

        if data.education:
            out += ["", "## Education"]
            for ed in data.education:
                out += self._education(ed)

        if data.skills:
            out += ["", "## Skills", ""]
            out += [f"- **{_one_line(g.category)}:** {', '.join(_one_line(i) for i in g.items)}" for g in data.skills]

        if data.certifications:
            out += ["", "## Certifications", ""]
            for cert in data.certifications:
                name = _link(cert.name, cert.url) if cert.url else _one_line(cert.name)
                extra = ", ".join(_one_line(x) for x in (cert.issuer, cert.date) if x)
                out.append(f"- {name}" + (f" — {extra}" if extra else ""))

        for section in data.additional_sections:
            out += ["", f"## {_one_line(section.title)}", ""] + _bullets(section.items)

        return "\n".join(out).rstrip() + "\n"

    @staticmethod
    def _experience(e: Experience) -> list[str]:
        block = ["", f"### {_one_line(e.title)} — {_one_line(e.company)}"]
        if meta := _meta(e.location, _date_range(e.start_date, e.end_date)):
            block.append(meta)
        if e.highlights:
            block += [""] + _bullets(e.highlights)
        return block

    @staticmethod
    def _project(p: Project) -> list[str]:
        heading = f"### {_one_line(p.name)}" + (f" — {_link('link', p.url)}" if p.url else "")
        block = ["", heading]
        if meta := _meta(_date_range(p.start_date, p.end_date)):
            block.append(meta)
        if p.description:
            block += ["", _one_line(p.description)]
        if p.highlights:
            block += [""] + _bullets(p.highlights)
        if p.technologies:
            block += ["", f"**Tech:** {', '.join(_one_line(t) for t in p.technologies)}"]
        return block

    @staticmethod
    def _education(ed: Education) -> list[str]:
        title = ", ".join(_one_line(x) for x in (ed.degree, ed.institution) if x)
        block = ["", f"### {title}"]
        if meta := _meta(ed.location, _date_range(ed.start_date, ed.end_date), ed.grade):
            block.append(meta)
        if ed.highlights:
            block += [""] + _bullets(ed.highlights)
        return block


register(MarkdownRenderer())
