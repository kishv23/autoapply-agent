"""New job sites: feeds parse, remote jobs closed to India are dropped, links are recognised."""
import pytest

from autoapply import db


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


class R:
    def __init__(self, data=None, content=b""):
        self._d, self.content = data, content
    def raise_for_status(self): pass
    def json(self): return self._d


def test_feeds(monkeypatch):
    from autoapply.discovery import feeds
    rss = b"""<rss><channel><item><title>Acme: Product Intern</title><link>https://weworkremotely.com/remote-jobs/acme-pi</link>
      <region>Anywhere in the World</region><description>&lt;p&gt;Ship things&lt;/p&gt;</description></item></channel></rss>"""
    data = {
        "remotive.com": {"jobs": [{"title": "Product Intern", "company_name": "Beta", "url": "https://remotive.com/remote-jobs/x/1",
                                   "candidate_required_location": "Worldwide", "description": "<b>hi</b>"},
                                  {"title": "Product Intern", "company_name": "Gamma", "url": "https://remotive.com/remote-jobs/x/2",
                                   "candidate_required_location": "USA Only", "description": ""}]},
        "remoteok.com": [{"legal": "x"}, {"position": "Senior Accountant", "company": "Nope", "url": "https://remoteok.com/1"}],
        "jobicy.com": {"jobs": [{"jobTitle": "AI Engineer Intern", "companyName": "Delta", "url": "https://jobicy.com/jobs/9",
                                 "jobGeo": "APAC", "jobExcerpt": "x"}]},
        "himalayas.app": {"jobs": [], "nextCursor": None},
        "arbeitnow.com": {"data": [{"title": "Product Intern", "company_name": "Eps", "url": "https://www.arbeitnow.com/jobs/e",
                                    "remote": False, "location": "Berlin"}]},
    }
    def fake_get(url, **kw):
        if "weworkremotely" in url:
            return R(content=rss)
        return R(next(v for k, v in data.items() if k in url))
    monkeypatch.setattr(feeds, "_get", fake_get)
    monkeypatch.setattr(feeds.time, "sleep", lambda s: None)
    monkeypatch.setattr(feeds, "title_ok", lambda t: "intern" in (t or "").lower())
    st = feeds.run(["product intern"])
    got = {r["company"]: r for r in db.rows("SELECT company, source, is_remote FROM jobs")}
    assert set(got) == {"Beta", "Acme", "Delta"}             # USA-only dropped, accountant dropped, Berlin on-site dropped
    assert got["Acme"]["source"] == "weworkremotely" and got["Beta"]["is_remote"] == 1
    assert st["not_open_to_india"] == 1


def test_open_to_india():
    from autoapply.discovery.feeds import open_to_india
    assert open_to_india("Worldwide") and open_to_india("India, Singapore") and open_to_india("") and open_to_india("APAC")
    assert not open_to_india("USA Only") and not open_to_india("Europe") and not open_to_india("Canada, US")


def test_new_sites_recognised_and_listed():
    from autoapply.ats_detect import detect, channel_for
    from autoapply import web
    assert detect("https://www.iimjobs.com/j/founders-office-1")[0] == "iimjobs"
    assert channel_for("instahyre") == "instahyre" and channel_for("remotive") == "other"
    rows = {r["key"]: r for r in web.sources_view()}
    assert len(rows) >= 50 and rows["iimjobs"]["kind"] == "portal" and rows["remotive"]["kind"] == "feed"
    assert rows["workday"]["auto"] and not rows["taleo"]["auto"] and rows["instahyre"]["auto"]
    from autoapply.settings import CONFIG
    assert "glassdoor" in CONFIG["connections"] and CONFIG["ramp"]["channel_caps"]["indeed"] == 10


def test_board_that_blocks_us_is_rested(monkeypatch):
    import logging
    import jobspy
    import pandas as pd
    from autoapply.discovery import boards
    from autoapply.settings import CONFIG
    calls = []
    def fake(site_name, **kw):
        calls.append(list(site_name))
        if "linkedin" in site_name:
            logging.getLogger("jobspy.linkedin").error("response status code 429 (blocked: use a proxy)")
        return pd.DataFrame()
    monkeypatch.setattr(jobspy, "scrape_jobs", fake)
    monkeypatch.setattr(boards.time, "sleep", lambda s: None)
    monkeypatch.setitem(CONFIG["search"], "locations", [{"name": "India", "location": "India", "sites": ["linkedin", "indeed", "google"]}])
    st = boards.run(["product intern", "gtm engineer"])
    assert calls == [["linkedin", "indeed"], ["indeed"]]          # google dropped; linkedin rested after its 429
    assert st["resting"] == ["linkedin"]
