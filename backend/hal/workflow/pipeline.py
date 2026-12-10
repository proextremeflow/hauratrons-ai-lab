"""Production pipeline definitions, default agent roles and seed data."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentRole, Project, Setting


@dataclass(frozen=True)
class StageDef:
    key: str
    title: str
    agent_role: str
    depends_on: tuple[str, ...] = ()
    gate: str = ""  # "" = none, "optional" = job option, "always" = owner approval always required
    description: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)


SOFTWARE_PIPELINE: tuple[StageDef, ...] = (
    StageDef("requirements", "Requirements", "product_analyst", (), "", "Turns the directive into requirements and acceptance criteria."),
    StageDef("market_analysis", "Market analysis", "business_analyst", ("requirements",), "", "Model-generated market view; every claim needs verification."),
    StageDef("creative_direction", "Creative direction", "creative_director", ("requirements",), "", "Concept, tone, visual language and asset requests."),
    StageDef("architecture", "Architecture", "architect", ("requirements", "market_analysis", "creative_direction"), "optional",
             "Components, technology choices and the structured implementation task list."),
    StageDef("asset_generation", "Asset generation", "artist", ("creative_direction",), "", "Images from ComfyUI over the private network."),
    StageDef("implementation", "Implementation", "developer", ("architecture", "asset_generation"), "", "Writes code and tests for the first planned task."),
    StageDef("review", "Independent review", "reviewer", ("implementation",), "", "A second model reviews the code before it runs."),
    StageDef("testing", "Automated testing", "qa", ("review",), "", "Runs the test suite in the isolated runner."),
    StageDef("build", "Build", "release_engineer", ("testing",), "", "Byte-compiles and packages the sources with checksums."),
    StageDef("release_candidate", "Release candidate", "release_engineer", ("build",), "always",
             "Assembles the evidence bundle. Owner approval marks it a release candidate; nothing is published."),
)

PLANNING_PIPELINE: tuple[StageDef, ...] = (
    *SOFTWARE_PIPELINE[:5],
    StageDef("planning_report", "Planning report", "release_engineer", ("architecture", "asset_generation"), "always",
             "Compiles requirements, analysis, direction and architecture into one handover document."),
)

PIPELINES = {"software": SOFTWARE_PIPELINE, "planning": PLANNING_PIPELINE}

# Project kind -> pipeline. Android projects build through GitHub Actions (Release Center);
# the code-writing stages here run Python only, so Android jobs stop at a planning report.
PIPELINE_FOR_KIND = {"python": "software", "android_capacitor": "planning", "generic": "planning"}

LLM_STAGES = {"requirements", "market_analysis", "creative_direction", "architecture", "implementation", "review"}


DEFAULT_ROLES: list[dict[str, str]] = [
    {"key": "director", "name": "Director", "responsibility": "Planning and coordination across stages (not used by the v0.1 pipeline).",
     "prompt": "You are the production director of a small software studio. You plan work, keep scope realistic and state risks plainly."},
    {"key": "product_analyst", "name": "Product Analyst", "responsibility": "Requirements and acceptance criteria.",
     "prompt": "You are a senior product analyst. You turn a product directive into precise, testable requirements. "
               "You never invent facts about the owner's business; unknowns become open questions."},
    {"key": "business_analyst", "name": "Business Analyst", "responsibility": "Market and business model view.",
     "prompt": "You are a business analyst. You have no live market data, so every statement about competitors, prices "
               "or market size is an assumption that must be listed for verification."},
    {"key": "creative_director", "name": "Creative Director", "responsibility": "Concept, tone, aesthetics and asset requests.",
     "prompt": "You are a creative director with a strong, specific point of view. Avoid generic aesthetics. "
               "Asset prompts must describe images without any text or lettering in them."},
    {"key": "artist", "name": "Artist", "responsibility": "Image assets through ComfyUI (no language model).",
     "prompt": "Not used: the artist stage sends creative-direction prompts to ComfyUI."},
    {"key": "architect", "name": "Architect", "responsibility": "Architecture and the structured implementation plan.",
     "prompt": "You are a principal software architect. You choose simple, secure designs, explain trade-offs, and "
               "break work into small tasks with verifiable acceptance criteria."},
    {"key": "developer", "name": "Developer", "responsibility": "Implementation with tests.",
     "prompt": "You are a senior Python engineer. You write small, correct, well-tested code using only the standard "
               "library, with clear names and no placeholder logic."},
    {"key": "reviewer", "name": "Reviewer", "responsibility": "Independent code review before execution.",
     "prompt": "You are an independent code reviewer and security engineer. You did not write this code. You check it "
               "against the requirements, look for bugs, unsafe behaviour and weak tests, and you are strict but fair."},
    {"key": "qa", "name": "QA", "responsibility": "Automated tests in the isolated runner (no language model).",
     "prompt": "Not used: the testing stage executes the generated test suite in the sandbox runner."},
    {"key": "security", "name": "Security", "responsibility": "Security audit (planned).",
     "prompt": "You are an application security engineer."},
    {"key": "release_engineer", "name": "Release Engineer", "responsibility": "Build, packaging and release candidates (no language model in v0.1).",
     "prompt": "Not used by a model in v0.1: build and release candidate stages are deterministic."},
    {"key": "knowledge_manager", "name": "Knowledge Manager", "responsibility": "Documentation (planned, local model).",
     "prompt": "You maintain concise technical documentation."},
    {"key": "iot_engineer", "name": "IoT Engineer", "responsibility": "Device integration (planned).",
     "prompt": "You integrate embedded devices safely; you never enable physical actuation without safeguards."},
]

DEFAULT_PROJECTS: list[dict[str, str]] = [
    {"slug": "sandbox", "name": "Sandbox", "kind": "python",
     "description": "Python projects that run end to end: code, tests and build in the isolated runner."},
    {"slug": "plot-armor-android", "name": "Plot Armor Android", "kind": "android_capacitor",
     "github_repo": "proextremeflow/plot-armor-android", "default_branch": "main",
     "description": "Reference project. Builds run in GitHub Actions (workflow android.yml, artifact plot-armor-debug-apk)."},
]


def seed(db: Session) -> None:
    existing = {r.key for r in db.scalars(select(AgentRole))}
    for r in DEFAULT_ROLES:
        if r["key"] not in existing:
            db.add(AgentRole(key=r["key"], name=r["name"], responsibility=r["responsibility"], system_prompt=r["prompt"]))
    slugs = {p.slug for p in db.scalars(select(Project))}
    for p in DEFAULT_PROJECTS:
        if p["slug"] not in slugs:
            db.add(Project(**p))
    if db.get(Setting, "global_monthly_budget_usd") is None:
        db.add(Setting(key="global_monthly_budget_usd", value=0.0))
