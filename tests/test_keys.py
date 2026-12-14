"""API keys: several per service, automatic switching when one runs out, alerts, adding keys from the dashboard."""
import pytest

from autoapply import db

K1, K2 = "gsk_" + "a" * 40, "gsk_" + "b" * 40
S1, S2 = "s" * 40, "t" * 40


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    for n in ["GROQ_API_KEY", "GROQ_API_KEY_2", "SERPER_API_KEY", "SERPER_API_KEY_2", "GEMINI_API_KEY", "GEMINI_API_KEY_2"]:
        monkeypatch.delenv(n, raising=False)
    from autoapply import keys, notify
    monkeypatch.setattr(keys, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(notify, "send", lambda t: None)


def test_llm_switches_to_second_key(monkeypatch):
    from autoapply import llm, keys
    monkeypatch.setenv("GROQ_API_KEY", K1); monkeypatch.setenv("GROQ_API_KEY_2", K2)
    slot = {"base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY", "model": "m1"}
    monkeypatch.setattr(llm, "_candidates", lambda smart: [slot])
    used = []
    def fake(slot, system, user, retries, image_b64, key, *_):
        used.append(key)
        if key == K1:
            raise llm.QuotaError("Error code: 429 - Rate limit reached on tokens per day (TPD). Please try again in 8m56s")
        return {"ok": True}, 123
    monkeypatch.setattr(llm, "_chat_one", fake)
    assert llm.chat_json("s", "u") == {"ok": True} and used == [K1, K2]
    assert [v for _, v in keys.candidates("GROQ_API_KEY", "m1")] == [K2]          # key 1 rests until its reset
    v = keys.view()
    groq = next(p for p in v["providers"] if p["env"] == "GROQ_API_KEY")
    assert groq["keys"][0]["status"] in ("partly", "resting") and groq["keys"][1]["used"] == 123
    assert "Switched to the next Groq key" in v["alerts"][0]["msg"]
    used.clear(); llm.chat_json("s", "u"); assert used == [K2]                     # no time wasted on the resting key


def test_alert_when_no_key_left(monkeypatch):
    from autoapply import llm, keys
    monkeypatch.setenv("GROQ_API_KEY", K1)
    slot = {"base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY", "model": "m1"}
    monkeypatch.setattr(llm, "_candidates", lambda smart: [slot])
    monkeypatch.setattr(llm, "_chat_one", lambda *a: (_ for _ in ()).throw(llm.QuotaError("429 tokens per day")))
    with pytest.raises(RuntimeError):
        llm.chat_json("s", "u")
    a = keys.view()["alerts"][0]
    assert a["severe"] and "NO working Groq key left" in a["msg"]


def test_serper_moves_to_next_account(monkeypatch):
    from autoapply.discovery import search
    from autoapply import keys
    monkeypatch.setenv("SERPER_API_KEY", S1); monkeypatch.setenv("SERPER_API_KEY_2", S2)
    class Resp:
        def __init__(self, code, text="", data=None): self.status_code, self.text, self._d = code, text, data
        def json(self): return self._d
    def post(url, json, headers, timeout):
        return Resp(400, '{"message":"Not enough credits"}') if headers["X-API-KEY"] == S1 else Resp(200, "", {"organic": [{"link": "x"}]})
    monkeypatch.setattr(search.requests, "post", post)
    assert search.serper("q") == [{"link": "x"}]
    assert [v for _, v in keys.candidates("SERPER_API_KEY")] == [S2]
    p = next(p for p in keys.view()["providers"] if p["env"] == "SERPER_API_KEY")
    assert p["keys"][0]["status"] == "used_up" and p["working"] == 1


def test_add_key_appends_to_env(monkeypatch, tmp_path):
    from autoapply import keys
    (tmp_path / ".env").write_text("GEMINI_API_KEY=" + "g" * 39 + "\nOTHER=1")
    monkeypatch.setenv("GEMINI_API_KEY", "g" * 39)
    monkeypatch.setattr(keys, "test", lambda kid: {"ok": True, "msg": "works"})
    r = keys.add("GEMINI_API_KEY", "h" * 39)
    assert r["slot"] == "GEMINI_API_KEY_2"
    assert (tmp_path / ".env").read_text() == "GEMINI_API_KEY=" + "g" * 39 + "\nOTHER=1\nGEMINI_API_KEY_2=" + "h" * 39 + "\n"
    assert len(keys.candidates("GEMINI_API_KEY")) == 2
    with pytest.raises(ValueError):
        keys.add("GEMINI_API_KEY", "h" * 39)              # duplicate
    with pytest.raises(ValueError):
        keys.add("GEMINI_API_KEY", "bad key\nINJECT=1")   # not a key


def test_keys_of_one_account_share_a_limit(tmp_path, monkeypatch):
    from autoapply import db, keys
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "s.db"); db.init()
    for i, n in enumerate(["GROQ_API_KEY", "GROQ_API_KEY_2", "GROQ_API_KEY_3"]):
        monkeypatch.setenv(n, f"gsk_testkey{i}abcdefghijklmnop")
    monkeypatch.setattr(keys, "alert", lambda *a, **k: None)
    import autoapply.notify as nt; monkeypatch.setattr(nt, "send", lambda *a, **k: None)
    pool = keys.candidates("GROQ_API_KEY", "m")
    err = "Error code: 429 - Rate limit reached for model `m` in organization `org_SAME123` on tokens per day (TPD): Limit 200000"
    for kid, _ in pool[:2]:
        with db.conn() as c:
            c.execute("UPDATE api_keys SET last_error=? WHERE kid=?", (err, kid))
    keys.mark(pool[0][0], "quota", err, "m")
    left = [k for k, _ in keys.candidates("GROQ_API_KEY", "m")]
    assert pool[1][0] not in left and pool[2][0] in left        # same account rested together; unknown account still tried
    v = next(p for p in keys.view()["providers"] if p["env"] == "GROQ_API_KEY")
    assert "ONE Groq account" in v["shared_warning"]


def test_account_remembered_after_error_text_is_gone(tmp_path, monkeypatch):
    from autoapply import db, keys
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "o.db"); db.init()
    for i, n in enumerate(["GROQ_API_KEY", "GROQ_API_KEY_2"]):
        monkeypatch.setenv(n, f"gsk_orgtest{i}abcdefghijklmnop")
    monkeypatch.setattr(keys, "alert", lambda *a, **k: None)
    import autoapply.notify as nt; monkeypatch.setattr(nt, "send", lambda *a, **k: None)
    pool = keys.candidates("GROQ_API_KEY", "m")
    err = "Error code: 429 - Rate limit reached for model `m` in organization `org_ONE999` on tokens per minute (TPM): Limit 8000"
    keys.mark(pool[1][0], "quota", err, "m")                    # key 2 learns its account...
    with db.conn() as c:
        c.execute("UPDATE api_keys SET last_error=NULL, models_out='{}'")   # ...then its error text is cleared
    keys.mark(pool[0][0], "quota", err, "m")                    # key 1 hits the same account's limit
    assert keys.candidates("GROQ_API_KEY", "m") == []           # both rest together
