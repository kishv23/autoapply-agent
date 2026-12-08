"""Accounts tab logic: login detection, check, expiry, and the cross-process browser lock."""
import subprocess
import sys
import time

import pytest

from autoapply import db

LOGIN = """<html><body><h1>Sign in</h1><input type="password" id="pw">
<script>setTimeout(() => location.href = '{members}', {delay});</script></body></html>"""
MEMBERS = "<html><body><h1>Your feed</h1><p>Welcome back, Kishore</p></body></html>"
WALL = "<html><body><h1>Join now to see your feed</h1><p>Sign in to continue to the site</p></body></html>"


@pytest.fixture
def env(tmp_path, monkeypatch):
    from autoapply import connections
    from autoapply.apply import browser
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db"); db.init()
    monkeypatch.setattr(browser, "PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setattr(browser, "LOCK_FILE", tmp_path / "browser.lock")
    real = browser.Browser

    class Headless(real):
        def __init__(self, headless=None, wait=None):
            super().__init__(headless=True, wait=wait)
    monkeypatch.setattr(browser, "Browser", Headless)
    members = tmp_path / "members.html"; members.write_text(MEMBERS)
    wall = tmp_path / "wall.html"; wall.write_text(WALL)
    login = tmp_path / "login.html"; login.write_text(LOGIN.format(members=members.as_uri(), delay=4000))
    sites = {"demo": {"name": "Demo", "login": login.as_uri(), "check": members.as_uri(), "domain": "demo.test"}}
    monkeypatch.setattr(connections, "SITES", sites)
    return connections, sites, tmp_path, members, wall, login


def test_connect_detects_login(env):
    connections, sites, *_ = env
    # check page = login page first (not logged in yet), then the user "logs in" (page redirects after 4s)
    login = sites["demo"]["login"]
    sites["demo"]["check"] = login
    # after redirect we're on members.html; confirm step re-opens check -> make check the members page once there
    orig = connections.check_on_page
    calls = {"n": 0}

    def check_on_page(page, site):
        calls["n"] += 1
        if calls["n"] == 1:
            return orig(page, site)                    # first: still logged out
        sites["demo"]["check"] = env[3].as_uri()
        return orig(page, site)
    connections.check_on_page = check_on_page
    try:
        assert connections.connect_controlled("demo", timeout_min=1) == "connected"
    finally:
        connections.check_on_page = orig
    assert db.connection("demo")["status"] == "connected"


def test_check_marks_expired_when_logged_out(env, monkeypatch):
    connections, sites, tmp, members, wall, login = env
    sent = []
    monkeypatch.setattr(connections.notify, "send", lambda t: sent.append(t))
    assert connections.check(["demo"])["demo"] == "connected"
    sites["demo"]["check"] = wall.as_uri()               # site now shows a sign-in wall
    assert connections.check(["demo"])["demo"] == "expired"
    assert sent and "Demo" in sent[0]
    sites["demo"]["check"] = login.as_uri()              # password box -> logged out too
    assert connections.check(["demo"])["demo"] == "expired"


def test_profile_lock_blocks_second_process(env, tmp_path):
    from autoapply.apply import browser
    code = (f"import sys,time; sys.path.insert(0,{str(__import__('pathlib').Path(__file__).resolve().parent.parent)!r});"
            f"from autoapply.apply import browser; browser.LOCK_FILE=__import__('pathlib').Path({str(tmp_path / 'browser.lock')!r});"
            "l=browser._ProfileLock(); l.acquire(); print('held', flush=True); time.sleep(6); l.release()")
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    lock = browser._ProfileLock()
    with pytest.raises(TimeoutError):
        lock.acquire(timeout=2)
    lock.acquire(timeout=15)                              # gets it once the other process lets go
    lock.release()
    p.wait()


def test_chrome_flow_opens_normal_chrome_then_checks(env, monkeypatch):
    connections, sites, tmp, *_ = env
    launched = {}

    class FakeProc:
        def __init__(self, args):
            launched["args"] = args
        def wait(self, timeout=None):
            return 0                                   # the person closed the window
    monkeypatch.setattr(connections, "chrome_exe", lambda: "/fake/chrome")
    monkeypatch.setattr(connections, "_launch", FakeProc)
    assert connections.connect("demo") == "connected"
    args = launched["args"]
    assert args[0] == "/fake/chrome" and any(a.startswith("--user-data-dir=") for a in args)
    assert sites["demo"]["login"] in args and "--remote-debugging-port" not in " ".join(args)
