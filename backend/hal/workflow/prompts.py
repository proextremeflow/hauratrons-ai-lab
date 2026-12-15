"""Prompt construction for the language-model stages.

Each prompt carries the directive, the outputs it depends on (truncated), the
project knowledge base, any feedback from a failed review or test run, and an
explicit JSON shape. The shapes mirror ``schemas.py``.
"""

from __future__ import annotations

import json
from typing import Any

SECTION_LIMIT = 7000
KNOWLEDGE_LIMIT = 8000

SHAPES: dict[str, str] = {
    "requirements": """{
  "summary": "one paragraph",
  "target_users": ["..."],
  "functional_requirements": [{"id": "FR-1", "text": "...", "priority": "must|should|could"}],
  "non_functional_requirements": ["..."],
  "acceptance_criteria": ["testable statement", "..."],
  "out_of_scope": ["..."],
  "open_questions": ["..."]
}""",
    "market_analysis": """{
  "market_summary": "...",
  "target_segments": ["..."],
  "competitors": [{"name": "...", "notes": "..."}],
  "differentiation": ["..."],
  "monetization_options": ["..."],
  "risks": ["..."],
  "assumptions_to_verify": ["every factual market claim above that needs checking"]
}""",
    "creative_direction": """{
  "concept": "...",
  "tone": "...",
  "palette": ["#hex name", "..."],
  "typography": "...",
  "ux_principles": ["..."],
  "asset_requests": [{"name": "short-slug", "prompt": "image prompt with no text or lettering", "purpose": "..."}]
}""",
    "architecture": """{
  "overview": "...",
  "components": [{"name": "...", "responsibility": "..."}],
  "data_flow": "...",
  "technology_choices": [{"choice": "...", "rationale": "..."}],
  "risks": ["..."],
  "implementation_tasks": [{"id": "T1", "title": "...", "description": "...", "acceptance_criteria": ["..."], "depends_on": []}]
}""",
    "implementation": """{
  "summary": "what was implemented",
  "files": [{"path": "package_name/module.py", "content": "full file content"},
            {"path": "tests/test_module.py", "content": "full file content"}],
  "notes": "anything the reviewer should know"
}""",
    "review": """{
  "verdict": "approve" or "changes_required",
  "summary": "...",
  "issues": [{"severity": "blocker|major|minor|info", "file": "path", "description": "..."}]
}""",
}

PYTHON_SANDBOX_RULES = """Execution environment for the code you write (it is enforced, not advisory):
- Python 3.12, standard library only. pytest is available for tests. No pip installs.
- No network access at all. No subprocesses. No reading files outside the project directory.
- Put the code in one top-level package directory (with __init__.py) and tests in tests/test_*.py.
  Tests import the package by name; they are run from the project root with `python -m pytest`.
- At most 20 files, each under 60 KB. Allowed file types: .py .md .txt .json .toml .cfg .ini .csv
- Tests must be deterministic and finish within 60 seconds. No placeholder logic, no skipped tests."""


def _section(title: str, value: Any, limit: int = SECTION_LIMIT) -> str:
    if value is None or value == "" or value == {}:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, indent=1, ensure_ascii=False)
    if len(text) > limit:
        text = text[:limit] + "\n[truncated]"
    return f"## {title}\n{text}\n\n"


def _closing(stage: str) -> str:
    return (
        "Reply with exactly one JSON object in this shape (no markdown, no commentary):\n"
        f"{SHAPES[stage]}\n"
    )


def build(stage: str, ctx: dict[str, Any]) -> str:
    """ctx keys: directive, project, knowledge, outputs (stage -> dict), feedback, previous_files, task."""
    out = ctx.get("outputs", {})
    parts = [
        _section("Product directive from the owner", ctx["directive"]),
        _section("Project", ctx.get("project")),
    ]
    directive = ctx["directive"].lstrip().casefold()
    if directive.startswith(("/game ", "/gra ")):
        parts.append(
            "Game brief: design a small playable turn-based Python game. Separate deterministic "
            "rules from terminal I/O. Include a playable entry point, instructions and tests for "
            "valid and invalid actions, victory, defeat and replay. No input during import.\n\n"
        )
    elif directive.startswith(("/film ", "/movie ")):
        parts.append(
            "Film preproduction brief: create a Python package that returns a JSON-compatible "
            "shot list with original characters, continuity notes, camera movement, sound cues, "
            "and start/end times in milliseconds. Include tests for contiguous shots, positive "
            "duration and requested runtime. Deliver a storyboard plan only, never claim rendered video.\n\n"
        )
    if ctx.get("knowledge") and stage in {"requirements", "architecture", "implementation", "creative_direction"}:
        parts.append(_section("Project knowledge base (owner-provided reference)", ctx["knowledge"], KNOWLEDGE_LIMIT))

    if stage == "requirements":
        parts.append("Write the requirements for this product. Keep the first release small enough to build and test "
                     "automatically. List anything you had to assume as an open question.\n\n")
    elif stage == "market_analysis":
        parts.append(_section("Requirements", out.get("requirements")))
        parts.append("Give a market view for this product. You have no internet access: mark every competitor, price "
                     "or market-size statement as an assumption to verify.\n\n")
    elif stage == "creative_direction":
        parts.append(_section("Requirements", out.get("requirements")))
        parts.append("Define the creative direction. Request at most two image assets that the product really needs; "
                     "asset prompts must not ask for text, logos or real people.\n\n")
    elif stage == "architecture":
        parts.append(_section("Requirements", out.get("requirements")))
        parts.append(_section("Market analysis (unverified)", out.get("market_analysis"), 3000))
        parts.append(_section("Creative direction", out.get("creative_direction"), 3000))
        if ctx.get("pipeline") == "software":
            parts.append(PYTHON_SANDBOX_RULES + "\n\n")
            parts.append("Design the architecture and break the work into at most 6 implementation tasks. Task T1 must "
                         "be a self-contained core that can be implemented and fully tested within the rules above.\n\n")
        else:
            parts.append("Design the architecture for the project's real platform and break the work into at most 8 "
                         "implementation tasks with acceptance criteria.\n\n")
    elif stage == "implementation":
        arch = out.get("architecture") or {}
        tasks = arch.get("implementation_tasks") or []
        parts.append(_section("Requirements", out.get("requirements")))
        parts.append(_section("Architecture overview", {k: arch.get(k) for k in ("overview", "components", "data_flow")}, 4000))
        parts.append(_section("Task to implement now", tasks[0] if tasks else "the core of the requirements"))
        if ctx.get("previous_files"):
            parts.append(_section("Your previous version of the files", ctx["previous_files"], 20000))
        if ctx.get("feedback"):
            parts.append(_section("Fix these problems found in your previous version", ctx["feedback"], 8000))
        parts.append(PYTHON_SANDBOX_RULES + "\n\n")
        parts.append("Implement the task with tests that check its acceptance criteria. Return every file in full.\n\n")
    elif stage == "review":
        arch = out.get("architecture") or {}
        tasks = arch.get("implementation_tasks") or []
        parts.append(_section("Requirements", out.get("requirements")))
        parts.append(_section("Task that was implemented", tasks[0] if tasks else None))
        parts.append(_section("Code under review", ctx.get("files"), 40000))
        parts.append(PYTHON_SANDBOX_RULES + "\n\n")
        parts.append("Review the code before it is executed. Use changes_required only for blockers or major issues: "
                     "wrong behaviour, missing acceptance criteria, tests that do not test anything, unsafe code, or "
                     "anything that breaks the environment rules.\n\n")
    else:
        raise KeyError(stage)

    if ctx.get("feedback") and stage != "implementation":
        parts.append(_section("Owner feedback on your previous answer", ctx["feedback"], 4000))
    if ctx.get("repair"):
        parts.append(_section("Your previous reply was rejected", ctx["repair"], 2000))
    parts.append(_closing(stage))
    return "".join(p for p in parts if p)
