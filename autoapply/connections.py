"""Portal accounts: connect, check and disconnect LinkedIn, Naukri, Internshala, Wellfound, Unstop, Cutshort.

You always type your own password, in the portal's own login page, inside the agent's browser profile.
The agent never sees or stores passwords; it only keeps the site's login cookies in that profile, like any browser.

Status sources (strongest last):
  * Connect: watches the login tab until you've left the login page and no password box is showing, then
    opens a members-only page to confirm.
  * Check:   opens the members-only page quietly; a bounce to a login page or a password box = logged out.
  * Applying: if any application meets a login wall, that portal is marked 'expired' and you get an alert.
"""
import os
import re
import shutil
import subprocess
import time

from . import db, notify
from .settings import CONFIG

SITES = CONFIG.get("connections", {})
LOGIN_RE = re.compile(r"/login|/signin|sign-in|/nlogin|/auth|/uas/|/authwall|/checkpoint|accounts\.google|/register|/signup", re.I)
SIGNED_OUT_TEXT = re.compile(r"\b(sign in|log in|login)\b.{0,40}\b(to continue|to apply|to view|to see)\b|join now to|"
                             r"create (a free |your )?account to", re.I)


def _password_visible(page) -> bool:
    try:
        return page.evaluate("""() => [...document.querySelectorAll('input[type=password]')]
                                 .some(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })""")
    except Exception:
        return False


def _has_cookie(page, site: str) -> bool | None:
    name = SITES[site].get("cookie")
    if not name:
        return None
    try:
        return any(c["name"] == name and SITES[site]["domain"] in c["domain"] for c in page.context.cookies())
    except Exception:
        return None


def check_on_page(page, site: str) -> tuple[bool, str]:
    """Open the members-only page in `page`; returns (logged_in, reason)."""
    cfg = SITES[site]
    try:
        page.goto(cfg["check"], wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3500)
    except Exception as e:
        return False, f"couldn't open {cfg['check']}: {str(e).splitlines()[0][:120]}"
    if LOGIN_RE.search(page.url):
        return False, "redirected to the login page"
    if _password_visible(page):
        return False, "page is asking for a password"
    try:
        if SIGNED_OUT_TEXT.search(page.inner_text("body")[:4000]):
            return False, "page says to sign in"
    except Exception:
        pass
    if _has_cookie(page, site) is False:
        return False, f"{cfg.get('cookie')} sign-in cookie missing"
    if cfg.get("signed_in_text"):
        try:
            if not re.search(cfg["signed_in_text"], page.inner_text("body")[:20000], re.I):
                return False, "page opened but doesn't look signed in"
        except Exception:
            pass
    return True, "members page opened normally"


def check(sites: list[str] | None = None, alert: bool = True) -> dict:
    """Quietly check every (or the given) portal. Marks each connected / expired / not_connected."""
    from .apply.browser import Browser
    sites = sites or list(SITES)
    out = {}
    with Browser(wait=600) as b:
        for site in sites:
            before = db.connection(site)["status"]
            db.set_connection(site, "checking", "checking...")
            ok, why = check_on_page(b.page, site)
            if ok:
                db.set_connection(site, "connected", why)
            else:
                status = "expired" if before in ("connected", "expired") else "not_connected"
                db.set_connection(site, status, why)
                if alert and status == "expired" and before == "connected":
                    notify.send(f"{SITES[site]['name']} logged out ({why}). Reconnect it in the dashboard: Accounts tab.")
            out[site] = db.connection(site)["status"]
    return out


def _launch(args):
    return subprocess.Popen(args)


def chrome_exe() -> str | None:
    """The installed browser the agent uses (Edge or Chrome): the same program drives applications later,
    so the logins saved while you sign in keep working."""
    from .apply.browser import channel
    if channel() == "msedge":
        if os.name == "nt":
            for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
                if base:
                    p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
                    if os.path.exists(p):
                        return p
            return None
        return shutil.which("microsoft-edge") or shutil.which("msedge")
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                p = os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
                if os.path.exists(p):
                    return p
        return None
    for name in ("google-chrome", "google-chrome-stable", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    return mac if os.path.exists(mac) else None


def connect_in_chrome(sites: list[str], timeout_min: int = 15) -> dict:
    """SSO-friendly sign-in: opens a NORMAL Chrome window (not controlled by the agent) on the agent's profile with each
    portal's login page. You sign in any way you like (Google/LinkedIn SSO, OTP, password), then close the window.
    Afterwards the agent checks each portal quietly."""
    from .apply import browser
    exe = chrome_exe()
    if not exe:
        raise RuntimeError("Google Chrome not found")
    for s_ in sites:
        db.set_connection(s_, "connecting", "sign in in the Chrome window, then CLOSE that window")
    lock = browser._ProfileLock()
    lock.acquire(timeout=900)          # the agent must not use the profile while you're signing in
    try:
        prof = browser.profile_dir() if browser.PROFILE_DIR == browser.DATA / "browser_profile" else browser.PROFILE_DIR
        prof.mkdir(parents=True, exist_ok=True)
        proc = _launch([exe, f"--user-data-dir={prof}", "--no-first-run",
                                 "--no-default-browser-check", "--new-window", *[SITES[s_]["login"] for s_ in sites]])
        try:
            proc.wait(timeout=timeout_min * 60)
        except subprocess.TimeoutExpired:
            pass                       # still open: the check below waits until Chrome lets go of the profile
    finally:
        lock.release()
    deadline = time.time() + timeout_min * 60
    while True:                        # Chrome may still be closing / still open: retry until the profile is free
        try:
            return check(sites)
        except Exception as e:
            if time.time() > deadline:
                for s_ in sites:
                    db.set_connection(s_, "error", f"couldn't check after sign-in: {str(e).splitlines()[0][:150]}")
                return {s_: "error" for s_ in sites}
            time.sleep(5)


def connect(site: str, timeout_min: int = 10) -> str:
    """Connect one portal: real Chrome when installed (works with SSO), else a bot-controlled window."""
    mode = CONFIG.get("connect_mode", "auto")
    if mode in ("auto", "chrome") and chrome_exe():
        return connect_in_chrome([site], timeout_min=max(timeout_min, 15)).get(site, "error")
    return connect_controlled(site, timeout_min)


def connect_controlled(site: str, timeout_min: int = 10) -> str:
    """Open the portal's login page in a visible bot browser and wait for you to log in."""
    from .apply.browser import Browser
    cfg = SITES[site]
    db.set_connection(site, "connecting", "waiting for the agent's browser...")
    try:
        with Browser(headless=False, wait=900) as b:
            page = b.page
            # already logged in? (saves you a login)
            ok, why = check_on_page(page, site)
            if ok:
                db.set_connection(site, "connected", "already logged in")
                return "connected"
            page.goto(cfg["login"], wait_until="domcontentloaded")
            db.set_connection(site, "connecting", f"log in to {cfg['name']} in the browser window that just opened")
            deadline, good = time.time() + timeout_min * 60, 0
            while time.time() < deadline:
                page.wait_for_timeout(3000)   # (not time.sleep: Playwright must keep processing page events)
                if page.is_closed():
                    pages = [p for p in b.ctx.pages if not p.is_closed()]
                    if not pages:
                        db.set_connection(site, "not_connected", "browser window was closed before login finished")
                        return "not_connected"
                    page = pages[-1]
                left_login = not LOGIN_RE.search(page.url) and not _password_visible(page)
                good = good + 1 if left_login and _has_cookie(page, site) is not False else 0
                if good >= 2:           # stable for ~6 seconds: confirm on the members page
                    page.wait_for_timeout(2500)
                    ok, why = check_on_page(page, site)
                    if ok:
                        db.set_connection(site, "connected", "logged in")
                        db.rows("UPDATE site_state SET paused_until=NULL, fail_streak=0 WHERE site=?", (site,))
                        return "connected"
                    page.goto(cfg["login"], wait_until="domcontentloaded")   # e.g. OTP step not finished
                    good = 0
            db.set_connection(site, "not_connected", f"no login detected within {timeout_min} minutes")
            return "not_connected"
    except TimeoutError as e:
        db.set_connection(site, "error", str(e))
        return "error"


def disconnect(site: str) -> str:
    from .apply.browser import Browser
    with Browser(wait=600) as b:
        b.ctx.clear_cookies(domain=re.compile(re.escape(SITES[site]["domain"]) + "$"))
    db.set_connection(site, "not_connected", "disconnected by you")
    return "not_connected"


def mark_expired(site: str, why: str):
    """Called by the applying agent when a portal shows a login wall."""
    if site in SITES and db.connection(site)["status"] != "expired":
        db.set_connection(site, "expired", why)
        notify.send(f"{SITES[site]['name']} needs you to log in again ({why}). Dashboard: Accounts tab, Reconnect.")
