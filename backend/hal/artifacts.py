"""Artifact storage on the data volume with SHA-256 checksums."""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from .config import get_settings
from .models import Artifact

_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def safe_name(name: str) -> str:
    name = _SAFE.sub("_", name.strip())[:120].strip("._")
    return name or "artifact"


def store_bytes(
    db: Session,
    data: bytes,
    *,
    name: str,
    kind: str,
    media_type: str = "application/octet-stream",
    job_id: int | None = None,
    task_id: int | None = None,
    project_id: int | None = None,
    meta: dict[str, Any] | None = None,
) -> Artifact:
    root = get_settings().artifacts_dir
    folder = f"job-{job_id}" if job_id else (f"project-{project_id}" if project_id else "misc")
    rel = Path(folder) / f"{uuid.uuid4().hex[:12]}-{safe_name(name)}"
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    art = Artifact(
        job_id=job_id, task_id=task_id, project_id=project_id, name=safe_name(name), kind=kind, media_type=media_type,
        rel_path=str(rel), size=len(data), sha256=hashlib.sha256(data).hexdigest(), meta=meta or {},
    )
    db.add(art)
    db.flush()
    return art


def artifact_path(art: Artifact) -> Path:
    root = get_settings().artifacts_dir.resolve()
    path = (root / art.rel_path).resolve()
    if root not in path.parents:
        raise ValueError("artifact path escapes the artifact directory")
    return path


def zip_files(files: list[dict[str, str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.writestr(zipfile.ZipInfo(f["path"], date_time=(2020, 1, 1, 0, 0, 0)), f["content"])
    return buf.getvalue()
