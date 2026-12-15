from hal.workflow.prompts import build


def test_creative_briefs():
    assert "Game brief" in build("requirements", {"directive": "/gra karty"})
    assert "Film preproduction" in build("review", {"directive": "/film rain"})
    assert "Game brief" not in build("requirements", {"directive": "ledger"})
