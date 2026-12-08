"""Firecrawl: reads careers pages the local browser can't, stands in for Serper, stays inside its daily budget."""
import pytest

from autoapply import db


@pytest.fixture(autouse=True)
def tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test1234567890abcdef")
    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    for i in range(2, 21):
        monkeypatch.delenv(f"SERPER_API_KEY_{i}", raising=False)


class R:
    def __init__(self, code, data): self.status_code, self._d, self.text = code, data, str(data)
    def json(self): return self._d


def test_scrape_to_jobs_and_budget(monkeypatch):
    import requests
    from autoapply.discovery import career_pages, firecrawl
    calls = []
    def post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        md = "# Careers\n[Product Intern](https://acme.keka.com/careers/jobdetails/1)\n[Senior Manager, Finance](https://acme.keka.com/careers/jobdetails/2)"
        return R(200, {"success": True, "data": {"markdown": md, "links": [], "metadata": {"title": "Careers | Acme"}}})
    monkeypatch.setattr(requests, "post", post)
    jobs = career_pages.scan_firecrawl("https://acme.keka.com/careers")
    assert [j["title"] for j in jobs] == ["Product Intern"] and jobs[0]["company"] == "Acme"
    assert firecrawl.budget_left() == 29
    firecrawl.CONFIG["firecrawl"] = {"credits_per_day": 1}
    try:
        assert not firecrawl.available()
        with pytest.raises(RuntimeError):
            firecrawl.scrape("https://x.com/careers")
    finally:
        firecrawl.CONFIG["firecrawl"] = {"credits_per_day": 30}
    assert len(calls) == 1


def test_search_falls_back_to_firecrawl_and_rotates_keys(monkeypatch):
    import requests
    from autoapply.discovery import search
    monkeypatch.setenv("FIRECRAWL_API_KEY_2", "fc-second1234567890abc")
    seen = []
    def post(url, json=None, headers=None, timeout=None):
        seen.append(headers["Authorization"])
        if len(seen) == 1:
            return R(402, {"error": "Insufficient credits"})
        return R(200, {"success": True, "data": {"web": [{"url": "https://acme.com/careers", "title": "Acme careers"}]}})
    monkeypatch.setattr(requests, "post", post)
    res = search.serper("acme careers")
    assert res == [{"link": "https://acme.com/careers", "title": "Acme careers", "snippet": ""}]
    assert seen[0] != seen[1]                          # used-up key -> next key
