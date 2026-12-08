"""Background jobs for the portal (discover, apply, connect...) plus a live activity log.

Everything the engine prints goes into an in-memory log the portal streams, and is also kept in data/activity.log.
"""
import io
import itertools
import sys
import threading
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from .settings import DATA, now

_LOG = deque(maxlen=3000)
_SEQ = itertools.count(1)
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="task")
TASKS: dict[int, dict] = {}
_TID = itertools.count(1)
_local = threading.local()


def log(line: str, level: str = "info"):
    line = line.rstrip()
    if not line:
        return
    task = getattr(_local, "task", None)
    if task is not None and not line.startswith(("started ", "finished ")):
        task["last"] = line.strip()[:200]
    entry = {"n": next(_SEQ), "t": now().strftime("%H:%M:%S"), "msg": line[:1000], "level": level,
             "task": task["name"] if task else None}
    with _LOCK:
        _LOG.append(entry)
    try:
        lf = DATA / "activity.log"
        if lf.exists() and lf.stat().st_size > 5_000_000:
            lf.replace(DATA / "activity.old.log")
        with open(lf, "a", encoding="utf-8") as f:
            f.write(f"{entry['t']} {('[' + entry['task'] + '] ') if entry['task'] else ''}{line}\n")
    except Exception:
        pass


def progress(msg: str):
    """Set the current task's progress line (what the portal shows under the spinner)."""
    task = getattr(_local, "task", None)
    if task is not None:
        task["progress"] = msg[:200]
    log(msg)


def logs_since(n: int) -> list[dict]:
    with _LOCK:
        return [e for e in _LOG if e["n"] > n]


class _Tee(io.TextIOBase):
    """Copies print() output into the activity log (and still to the console)."""

    def __init__(self, orig):
        self.orig, self.buf = orig, ""

    def write(self, s):
        try:
            self.orig.write(s)
        except Exception:
            pass
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            log(line, "error" if line.lstrip().startswith(("!", "Traceback")) else "info")
        return len(s)

    def flush(self):
        try:
            self.orig.flush()
        except Exception:
            pass


def capture_stdout():
    if not isinstance(sys.stdout, _Tee):
        sys.stdout = _Tee(sys.stdout)


def running(name: str | None = None) -> list[dict]:
    return [t for t in TASKS.values() if t["status"] == "running" and (name is None or t["name"] == name)]


def submit(name: str, fn, *args, unique: bool = True, **kwargs) -> dict:
    """Run fn in the background. unique=True: don't start a second copy of the same task."""
    if unique and running(name):
        return running(name)[0]
    tid = next(_TID)
    task = {"id": tid, "name": name, "status": "running", "started": now().isoformat(timespec="seconds"),
            "result": None, "error": None}
    TASKS[tid] = task

    def run():
        _local.task = task
        log(f"started {name}")
        try:
            task["result"] = fn(*args, **kwargs)
            task["status"] = "done"
            if isinstance(task["result"], dict) and task["result"].get("summary"):
                task["summary"] = task["result"]["summary"]
            log(f"finished {name}: {str(task['result'])[:300]}")
        except Exception as e:
            task["status"], task["error"] = "failed", str(e)[:500]
            log(f"{name} failed: {e}", "error")
            for line in traceback.format_exc().splitlines()[-6:]:
                log(line, "error")
        finally:
            task["ended"] = now().isoformat(timespec="seconds")
            _local.task = None
    _POOL.submit(run)
    return task


def recent(limit: int = 15) -> list[dict]:
    return sorted(TASKS.values(), key=lambda t: -t["id"])[:limit]
