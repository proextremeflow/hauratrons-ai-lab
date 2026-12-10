"""Google Play Developer API integration - interface only, NOT implemented.

Planned scope (see docs/ROADMAP.md, phase 5):

* Authenticate with a dedicated Google Cloud service account that has access
  only to the target app in Play Console (least privilege).
* Upload an AAB built by GitHub Actions to the *internal testing* track using
  the Android Publisher API v3 edits flow (edits.insert -> edits.bundles.upload
  -> edits.tracks.update -> edits.commit).
* Every upload requires an owner approval record. Production track releases,
  pricing changes and signing-key operations are out of scope for automation
  and stay manual in Play Console.

Nothing in this module talks to Google today. ``status()`` says so explicitly
so the interface never implies a working integration.
"""

from __future__ import annotations

from typing import Any


def status() -> dict[str, Any]:
    return {
        "implemented": False,
        "state": "not implemented",
        "detail": (
            "Google Play publishing is not built yet. Planned: internal testing track uploads through the "
            "Android Publisher API with a dedicated service account, each upload gated by owner approval."
        ),
        "requirements": [
            "Google Play Console developer account with the app created",
            "Play App Signing enabled; upload key kept offline by the owner",
            "Service account with release permissions for this app only",
            "AAB release workflow in the app repository, triggered only from a protected tag",
        ],
    }


class PlayPublisher:
    """Placeholder that refuses to act, so a caller cannot mistake it for a working integration."""

    def upload_to_internal_testing(self, *_: Any, **__: Any) -> None:
        raise NotImplementedError("Google Play integration is not implemented in this version.")
