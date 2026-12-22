"""Structured resume data. Its JSON schema is what the agent must fill in for ``generate_resume``."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
_PRESENT = {"present", "current", "now", "ongoing"}
_DATE_HINT = "Use 'YYYY', 'YYYY-MM', 'MM/YYYY', 'Mon YYYY' (e.g. 'Mar 2021') or 'Present'."


def _parse_date(value: str) -> tuple[int, int] | None:
    """Return (year, month) for comparison, (9999, 12) for 'Present', or None if unrecognised."""
    v = value.strip().lower().rstrip(".")
    if v in _PRESENT:
        return (9999, 12)
    if m := re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", v):
        month = int(m.group(2) or 1)
        return (int(m.group(1)), month) if 1 <= month <= 12 else None
    if m := re.fullmatch(r"(\d{1,2})/(\d{4})", v):
        month = int(m.group(1))
        return (int(m.group(2)), month) if 1 <= month <= 12 else None
    if m := re.fullmatch(r"([a-z]+)\.?,?\s+(\d{4})", v):
        month = _MONTHS.get(m.group(1))
        return (int(m.group(2)), month) if month else None
    return None


def _check_date(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    if _parse_date(value) is None:
        raise ValueError(f"Unrecognised date {value!r}. {_DATE_HINT}")
    return value.strip()


class _Dated(BaseModel):
    start_date: str | None = Field(None, description=f"Start date. {_DATE_HINT}")
    end_date: str | None = Field(None, description=f"End date, or 'Present'. {_DATE_HINT}")

    @field_validator("start_date", "end_date")
    @classmethod
    def _valid_dates(cls, v: str | None) -> str | None:
        return _check_date(v)

    @model_validator(mode="after")
    def _start_before_end(self) -> "_Dated":
        if self.start_date and self.end_date:
            if _parse_date(self.start_date) > _parse_date(self.end_date):  # type: ignore[operator]
                raise ValueError(f"start_date {self.start_date!r} is after end_date {self.end_date!r}")
        return self


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Link(_Strict):
    label: str = Field(..., min_length=1, description="e.g. 'GitHub', 'Portfolio', 'LinkedIn'")
    url: str = Field(..., min_length=1)


class Contact(_Strict):
    full_name: str = Field(..., min_length=1, description="Candidate's full name (required).")
    headline: str | None = Field(None, description="Short professional title, e.g. 'Senior Backend Engineer'.")
    email: EmailStr | None = None
    phone: str | None = None
    location: str | None = None
    links: list[Link] = Field(default_factory=list)


class Experience(_Strict, _Dated):
    title: str = Field(..., min_length=1)
    company: str = Field(..., min_length=1)
    location: str | None = None
    highlights: list[str] = Field(default_factory=list, description="Achievement bullets, most impactful first.")


class Education(_Strict, _Dated):
    institution: str = Field(..., min_length=1)
    degree: str | None = Field(None, description="e.g. 'B.Tech in Computer Science'")
    location: str | None = None
    grade: str | None = Field(None, description="GPA / percentage / class, as stated by the source.")
    highlights: list[str] = Field(default_factory=list)


class Project(_Strict, _Dated):
    name: str = Field(..., min_length=1)
    url: str | None = None
    description: str | None = None
    technologies: list[str] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)


class SkillGroup(_Strict):
    category: str = Field(..., min_length=1, description="e.g. 'Languages', 'Frameworks', 'Cloud'")
    items: list[str] = Field(..., min_length=1)


class Certification(_Strict):
    name: str = Field(..., min_length=1)
    issuer: str | None = None
    date: str | None = Field(None, description=_DATE_HINT)
    url: str | None = None

    @field_validator("date")
    @classmethod
    def _valid_date(cls, v: str | None) -> str | None:
        return _check_date(v)


class CustomSection(_Strict):
    title: str = Field(..., min_length=1, description="e.g. 'Awards', 'Publications', 'Languages'")
    items: list[str] = Field(..., min_length=1)


class ResumeData(_Strict):
    """Everything known about the candidate, merged from chat text, files and URLs. Never invent data."""

    contact: Contact
    summary: str | None = Field(None, description="2-4 sentence professional summary.")
    experience: list[Experience] = Field(default_factory=list, description="Most recent first.")
    education: list[Education] = Field(default_factory=list, description="Most recent first.")
    projects: list[Project] = Field(default_factory=list)
    skills: list[SkillGroup] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    additional_sections: list[CustomSection] = Field(default_factory=list)
    sources: list[str] = Field(
        default_factory=list,
        description="Where the data came from: 'chat', file paths and URLs actually read. Not rendered.",
    )
