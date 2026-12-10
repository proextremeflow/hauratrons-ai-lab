"""Structured outputs expected from each language-model stage, and JSON extraction."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class OutputError(ValueError):
    pass


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Requirement(_M):
    id: str = ""
    text: str
    priority: str = "should"


class Requirements(_M):
    summary: str
    target_users: list[str] = []
    functional_requirements: list[Requirement] = Field(min_length=1)
    non_functional_requirements: list[str] = []
    acceptance_criteria: list[str] = Field(min_length=1)
    out_of_scope: list[str] = []
    open_questions: list[str] = []


class Competitor(_M):
    name: str
    notes: str = ""


class MarketAnalysis(_M):
    market_summary: str
    target_segments: list[str] = []
    competitors: list[Competitor] = []
    differentiation: list[str] = []
    monetization_options: list[str] = []
    risks: list[str] = []
    assumptions_to_verify: list[str] = Field(min_length=1)


class AssetRequest(_M):
    name: str
    prompt: str
    purpose: str = ""


class CreativeDirection(_M):
    concept: str
    tone: str = ""
    palette: list[str] = []
    typography: str = ""
    ux_principles: list[str] = []
    asset_requests: list[AssetRequest] = []


class Component(_M):
    name: str
    responsibility: str


class TechChoice(_M):
    choice: str
    rationale: str = ""


class PlannedTask(_M):
    id: str
    title: str
    description: str
    acceptance_criteria: list[str] = []
    depends_on: list[str] = []


class Architecture(_M):
    overview: str
    components: list[Component] = Field(min_length=1)
    data_flow: str = ""
    technology_choices: list[TechChoice] = []
    risks: list[str] = []
    implementation_tasks: list[PlannedTask] = Field(min_length=1, max_length=8)


ALLOWED_SUFFIXES = {".py", ".md", ".txt", ".json", ".toml", ".cfg", ".ini", ".csv"}
MAX_FILES = 20
MAX_FILE_BYTES = 60_000


class SourceFile(_M):
    path: str
    content: str

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        v = v.strip().replace("\\", "/")
        p = PurePosixPath(v)
        if not v or p.is_absolute() or any(part in ("..", "", ".") for part in p.parts):
            raise ValueError(f"unsafe path {v!r}")
        if p.suffix.lower() not in ALLOWED_SUFFIXES:
            raise ValueError(f"file type not allowed: {v!r}")
        if any(part.startswith(".") for part in p.parts):
            raise ValueError(f"hidden paths are not allowed: {v!r}")
        return str(p)

    @field_validator("content")
    @classmethod
    def _size(cls, v: str) -> str:
        if len(v.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("file too large")
        return v


class Implementation(_M):
    summary: str
    files: list[SourceFile] = Field(min_length=1, max_length=MAX_FILES)
    notes: str = ""

    @field_validator("files")
    @classmethod
    def _tests_present(cls, files: list[SourceFile]) -> list[SourceFile]:
        paths = [f.path for f in files]
        if len(set(paths)) != len(paths):
            raise ValueError("duplicate file paths")
        if not any(PurePosixPath(p).name.startswith("test_") and p.endswith(".py") for p in paths):
            raise ValueError("at least one test_*.py file is required")
        return files


class ReviewIssue(_M):
    severity: Literal["blocker", "major", "minor", "info"] = "minor"
    file: str = ""
    description: str


class Review(_M):
    verdict: Literal["approve", "changes_required"]
    summary: str
    issues: list[ReviewIssue] = []


SCHEMAS: dict[str, type[_M]] = {
    "requirements": Requirements,
    "market_analysis": MarketAnalysis,
    "creative_direction": CreativeDirection,
    "architecture": Architecture,
    "implementation": Implementation,
    "review": Review,
}

_FENCE = re.compile(r"^```[a-zA-Z0-9]*\s*|\s*```$", re.M)


def extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = _FENCE.sub("", text).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise OutputError("the reply contains no JSON object") from None
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise OutputError(f"the reply is not valid JSON ({exc.msg} at char {exc.pos})") from None
    if not isinstance(data, dict):
        raise OutputError("the reply must be a JSON object")
    return data


def parse_stage_output(stage: str, text: str) -> dict[str, Any]:
    data = extract_json(text)
    try:
        return SCHEMAS[stage].model_validate(data).model_dump()
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:8])
        raise OutputError(f"the JSON does not match the required structure: {problems}") from None
