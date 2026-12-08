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
