"""One persistent browser profile (keeps your logins between runs)."""
import os
import threading
import time

from playwright.sync_api import sync_playwright

from ..settings import CONFIG, DATA

def channel() -> str:
    return "msedge" if CONFIG["apply"].get("browser", "chrome") in ("msedge", "edge") else "chrome"


def profile_dir():
    # separate profiles: Edge can't read Chrome's saved logins and vice versa
    return DATA / ("browser_profile_edge" if channel() == "msedge" else "browser_profile")


PROFILE_DIR = DATA / "browser_profile"
_LOCK = threading.Lock()   # one browser profile can only be open once: searches and applying take turns
LOCK_FILE = DATA / "browser.lock"


class _ProfileLock:
    """Cross-process lock, so the bot (scheduler) and the dashboard's Connect buttons never open the profile together."""

    def __init__(self):
        self.f = None

    def acquire(self, timeout: float | None = None):
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(LOCK_FILE, "a+")
        start = time.time()
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if timeout is not None and time.time() - start > timeout:
                    self.f.close(); self.f = None
                    raise TimeoutError("the bot's browser is busy (an application is running); try again in a few minutes")
                time.sleep(2)

    def release(self):
        if not self.f:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        finally:
            self.f.close(); self.f = None


class EdgeModeError(RuntimeError):
    pass


class Browser:
    """The agent's OWN browser profile (browser mode only). In Edge (extension) mode nothing may open it: that is what
    caused 'profile already in use' and 'Checking portal logins failed'. Pass allow=True only for `autoapply login`."""
    def __init__(self, headless: bool | None = None, wait: float | None = None, allow: bool = False):
        if CONFIG["apply"].get("mode", "extension") == "extension" and not allow:
            raise EdgeModeError("Edge mode: this is done in your own Edge by the AutoApply extension, not a separate browser")
        self.headless = CONFIG["apply"]["headless"] if headless is None else headless
        self.wait = wait            # seconds to wait for the profile; None = wait as long as needed
        self._plock = _ProfileLock()

    def __enter__(self):
        _LOCK.acquire()
        try:
            self._plock.acquire(self.wait)
        except Exception:
            _LOCK.release()
            raise
        try:
            return self._open()
        except Exception:
            self._plock.release()
            _LOCK.release()
            raise

    def _open(self):
        self._pw = sync_playwright().start()
        prof = profile_dir() if PROFILE_DIR == DATA / "browser_profile" else PROFILE_DIR   # tests override PROFILE_DIR
        prof.mkdir(parents=True, exist_ok=True)
        opts = dict(user_data_dir=str(prof), headless=self.headless,
                    chromium_sandbox=os.name == "nt",   # keep Chrome's security sandbox on (no "--no-sandbox" banner)
                    viewport={"width": 1366, "height": 900}, locale="en-IN", timezone_id="Asia/Kolkata")
        try:  # the real Edge / Chrome installed on Windows
            self.ctx = self._pw.chromium.launch_persistent_context(channel=channel(), **opts)
        except Exception:
            self.ctx = self._pw.chromium.launch_persistent_context(**opts)
        self.ctx.set_default_timeout(CONFIG["apply"]["page_timeout_ms"])
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        return self

    def __exit__(self, *exc):
        for step in (lambda: self.ctx.close(), lambda: self._pw.stop(), lambda: self._plock.release()):
            try:
                step()
            except Exception:
                pass
        try:
            _LOCK.release()
        except RuntimeError:
            pass


class Ephemeral:
    """A clean, separate browser window for company career pages (no login needed), so several can run in parallel.
    Each one has its own Playwright instance, so it is safe to use one per thread."""

    def __init__(self, headless: bool | None = None):
        self.headless = CONFIG["apply"]["headless"] if headless is None else headless

    def __enter__(self):
        self._pw = sync_playwright().start()
        opts = dict(headless=self.headless, chromium_sandbox=os.name == "nt")
        try:
            self.browser = self._pw.chromium.launch(channel=channel(), **opts)
        except Exception:
            self.browser = self._pw.chromium.launch(**opts)
        self.ctx = self.browser.new_context(viewport={"width": 1366, "height": 900}, locale="en-IN", timezone_id="Asia/Kolkata")
        self.ctx.set_default_timeout(CONFIG["apply"]["page_timeout_ms"])
        self.page = self.ctx.new_page()
        return self

    def __exit__(self, *exc):
        try:
            self.browser.close()
        finally:
            self._pw.stop()
