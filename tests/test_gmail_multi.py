"""Two inboxes: replies in each are matched to applications; a confirmation email marks the application as sent."""
import base64

import pytest

from autoapply import db

INBOX_A, INBOX_B = "first.inbox@example.com", "portal.inbox@example.com"


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


class Fake:
    def __init__(self, inbox, sent):
        self.inbox, self.sent, self._q = inbox, sent, ""
    def users(self): return self
    def messages(self): return self
    def list(self, userId, q, maxResults):
        self._q = q; return self
    def get(self, userId, id, format="full", metadataHeaders=None):
        self._id = id; return self
    def execute(self):
        if hasattr(self, "_id"):
            m = {**self.inbox, **self.sent}[self._id]; del self._id; return m
        pool = self.sent if "in:sent" in self._q else self.inbox
        return {"messages": [{"id": k} for k in pool]}


def msg(frm, subj, body, to=None):
    hs = [{"name": "From", "value": frm}, {"name": "Subject", "value": subj}, {"name": "Date", "value": "Mon, 7 Dec 2026 10:00:00 +0530"}]
    if to:
        hs.append({"name": "To", "value": to})
    return {"payload": {"headers": hs, "mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}},
            "snippet": body[:80]}


def test_two_inboxes(monkeypatch):
    from autoapply.inbox import gmail as G
    db.add_job({"source": "lever", "ats": "lever", "company": "Acme", "title": "Product Intern", "url": "https://x/1"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1, 'lever', 'needs_you')")
    boxes = {INBOX_A: Fake({}, {}),
             INBOX_B: Fake({"m1": msg("Acme Jobs <jobs@acme.example>", "Thank you for applying to Acme",
                                      "We received your application for Product Intern.")},
                           {"s1": msg("me", "Follow-up on my application: Product Intern", "Hi, following up",
                                      to="hr@acme.example")})}
    monkeypatch.setattr(G, "connected", lambda: sorted(boxes))
    monkeypatch.setattr(G, "service", lambda email=None: boxes[email])
    monkeypatch.setattr(G, "chat_json", lambda *a, **k: {"category": "acknowledged", "application_id": 1, "company": "Acme",
                                                         "summary": "application received"})
    out = G.run()
    assert set(out["inboxes"]) == set(boxes)
    app = db.rows("SELECT status, applied_at FROM applications")[0]
    assert app["status"] == "acknowledged" and app["applied_at"]          # the email proved it was sent
    e = {r["direction"]: r for r in db.rows("SELECT * FROM emails")}
    assert e["in"]["account"] == INBOX_B and e["out"]["category"] == "outbound"
