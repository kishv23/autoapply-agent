"""A model's malformed JSON is not a rate limit: the key keeps working; 'product' doesn't match 'production'."""
from autoapply import llm


def test_failed_json_retries_without_resting_key(monkeypatch):
    calls = []
    class C:
        class chat:
            class completions:
                @staticmethod
                def create(model, messages, **kw):
                    calls.append(kw)
                    if len(calls) == 1:
                        raise Exception("Error code: 400 - Failed to generate JSON. See 'failed_generation' for more details.")
                    class R: choices = [type("c", (), {"message": type("m", (), {"content": '{"ok": 1}'})()})()]; usage = None
                    return R()
    monkeypatch.setattr(llm, "client", lambda slot, key: C)
    monkeypatch.setattr(llm.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("should not wait")))
    out, _ = llm._chat_one({"model": "m", "base_url": "x"}, "sys", "user", 4, None, "k")
    assert out == {"ok": 1} and "response_format" in calls[0] and "response_format" not in calls[1]


def test_product_is_not_production():
    from autoapply.filters import title_ok
    assert not title_ok("Production Engineer Intern") and title_ok("Product Intern") and title_ok("Products Intern")


def test_a_refusing_service_never_stops_the_chain(monkeypatch):
    """Mistral said '402 You need a subscription' and 503s: the next model must take over, not 'AI busy' forever."""
    from autoapply import keys
    monkeypatch.setattr(llm, "_candidates", lambda smart: [
        {"base_url": "https://api.mistral.ai/v1", "key_env": "MISTRAL_API_KEY", "model": "m1"},
        {"base_url": "https://g/", "key_env": "GEMINI_API_KEY", "model": "g1"}])
    monkeypatch.setattr(keys, "candidates", lambda env, model=None: [("k_" + env, "val")])
    monkeypatch.setattr(keys, "record", lambda *a, **k: None)
    marked = []
    monkeypatch.setattr(keys, "mark", lambda kid, kind, *a: marked.append((kid, kind)))
    for err in (llm.QuotaError("not included in your free plan (402): You need a subscription"), RuntimeError("LLM call failed (m1): Error code: 503")):
        def one(slot, *a, _e=err, **k):
            if slot["model"] == "m1":
                raise _e
            return {"ok": 1}, 3
        monkeypatch.setattr(llm, "_chat_one", one)
        assert llm.chat_json("s", "u") == {"ok": 1}
    assert ("k_MISTRAL_API_KEY", "quota") in marked         # only that model rests; the key stays usable for others
