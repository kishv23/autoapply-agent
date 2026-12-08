"""Company careers pages, hands-off: followed automatically from any job that applies on a company's own board,
dead boards dropped, a directory of companies hiring for you."""
import pytest

from autoapply import db


@pytest.fixture(autouse=True)
def tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    from autoapply import settings
    store = {"greenhouse": [], "lever": [], "ashby": []}
    monkeypatch.setattr(settings, "load_companies", lambda: store)
    monkeypatch.setattr(settings, "save_companies", lambda c: store.update(c))
    from autoapply.discovery import companies
    monkeypatch.setattr(companies, "load_companies", lambda: store)
    monkeypatch.setattr(companies, "save_companies", lambda c: store.update(c))
    return store


def test_follows_companies_from_any_job_and_lists_them(tmp):
    from autoapply.discovery import companies as C
    jobs = [("linkedin", "Clay", "GTM Engineer", "https://jobs.ashbyhq.com/claylabs/123"),     # found on LinkedIn, applies on Ashby
            ("indeed", "Postman", "Product Intern", "https://job-boards.greenhouse.io/postman/jobs/9"),
            ("naukri", "Fairdeal Market", "Product Intern", "https://fairdealmarket.keka.com/careers/jobdetails/5"),
            ("greenhouse", "Postman", "AI Engineer Intern", "https://job-boards.greenhouse.io/postman/jobs/10")]
    for i, (src, co, t, url) in enumerate(jobs, 1):
        db.add_job({"source": src, "ats": "linkedin" if src == "linkedin" else src, "company": co, "title": t, "url": url})
        with db.conn() as c:
            c.execute("UPDATE jobs SET verdict='queued' WHERE id=?", (i,))
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status, applied_at) VALUES (4,'greenhouse','applied','2026-12-08')")
    assert C.follow_from_jobs() == 3
    assert tmp["ashby"] == ["claylabs"] and tmp["greenhouse"] == ["postman"]
    assert tmp["pages"] == ["https://fairdealmarket.keka.com/careers/"]
    assert C.follow_from_jobs() == 0                                              # not twice
    C.drop_dead(["ashby:claylabs"]); assert tmp["ashby"] == []
    d = C.directory()
    postman = next(x for x in d["companies"] if x["company"] == "Postman")
    assert postman["applied"] == 1 and postman["board"] == "https://job-boards.greenhouse.io/postman"
    assert d["followed"] == 2


def test_careers_link_must_be_the_companys_own_site():
    from autoapply.discovery.companies import _site_matches
    assert _site_matches("Postman", "https://www.postman.com/company/careers/")
    assert _site_matches("Fairdeal Market", "https://fairdealmarket.com/careers")
    assert not _site_matches("Bangalore Startup", "https://careers.microsoft.com/v2/global/en/locations")
    assert not _site_matches("Doit", "https://www.ziprecruiter.com/e/Doit-What-are")
