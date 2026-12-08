"""Company directory: grows from Common Crawl, swept in parallel through public job lists, dead boards dropped,
fitting openings land in Jobs."""
import json

import pytest

from autoapply import db


@pytest.fixture(autouse=True)
def tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    from autoapply.discovery import directory
    monkeypatch.setattr(directory.time, "sleep", lambda s: None)
    monkeypatch.setattr(directory, "import_known", lambda: 0)


class R:
    def __init__(self, ok=True, text="", data=None, code=200):
        self.ok, self.text, self._d, self.status_code = ok, text, data, code
    def json(self): return self._d
    def raise_for_status(self): pass


def test_harvest_from_common_crawl_then_sweep(monkeypatch):
    from autoapply.discovery import directory as D
    import requests
    def get(url, params=None, headers=None, timeout=None):
        if url.endswith("collinfo.json"):
            return R(data=[{"id": "CC-MAIN-2026-49"}])
        if params.get("showNumPages"):
            return R(data={"pages": 1})
        if "lever" in params["url"]:
            lines = ["https://jobs.lever.co/acme/1", "https://jobs.lever.co/acme/2", "https://jobs.lever.co/globex/9"]
            return R(text="\n".join(json.dumps({"url": u}) for u in lines))
        return R(text="")
    monkeypatch.setattr(requests, "get", get)
    out = D.harvest(pages_per_system=2)
    assert out["added"] == 2 and D.stats()["boards"] == 2
    assert D.harvest()["added"] == 0                          # remembers where it stopped
    # sweep: acme has a fitting role, globex is gone
    def lever(slug):
        if slug == "globex":
            e = requests.HTTPError(); e.response = R(code=404); raise e
        yield {"source": "lever", "ats": "lever", "company": "Acme", "title": "Product Intern", "url": "https://jobs.lever.co/acme/1",
               "location": "Bengaluru, India"}
        yield {"source": "lever", "ats": "lever", "company": "Acme", "title": "Senior Accountant", "url": "https://jobs.lever.co/acme/2"}
    from autoapply.discovery import ats
    monkeypatch.setitem(ats.FETCHERS, "lever", lever)
    s = D.sweep(workers=2)
    assert s == {"checked": 2, "new_jobs": 1, "hiring": 1, "dropped": 1}
    assert [r["title"] for r in db.rows("SELECT title FROM jobs")] == ["Product Intern"]
    st = D.stats(); assert st["boards"] == 1 and st["hiring_for_you"] == 1
    assert D.sweep()["checked"] == 0                         # checked today: not again until it's due
