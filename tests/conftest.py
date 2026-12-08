import pytest

# Tests of the agent's own browser window (browser mode). The product default is Edge mode, where that window is blocked.
BROWSER_MODE_FILES = {"test_agent.py", "test_connections.py", "test_live_regressions.py", "test_offline.py"}


@pytest.fixture(autouse=True)
def _mode_for_this_file(request, monkeypatch):
    from autoapply.settings import CONFIG
    if request.node.fspath.basename in BROWSER_MODE_FILES:
        monkeypatch.setitem(CONFIG["apply"], "mode", "browser")


@pytest.fixture(autouse=True, scope="session")
def _sample_resume_and_profile():
    """A fresh clone has no data/ of its own: tests use a made-up sample candidate (tests/fixtures), never real data."""
    import shutil
    from pathlib import Path
    from autoapply.settings import DATA
    fx = Path(__file__).parent / "fixtures"
    DATA.mkdir(parents=True, exist_ok=True)
    added = []
    for name in ("resume.pdf", "profile.json"):
        if not (DATA / name).exists():
            shutil.copy(fx / name, DATA / name); added.append(DATA / name)
    yield
    for p in added:
        p.unlink(missing_ok=True)
