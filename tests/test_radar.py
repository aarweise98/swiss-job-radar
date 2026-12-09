from app import ai, radar


def test_radar_centres_on_home():
    z = radar.build({"n": "Zürich", "la": 47.3769, "lo": 8.5417, "i": 25, "m": 60})
    names = {l["name"] for l in z["labels"]}
    assert "Winterthur" in names and "Basel" not in names
    assert z["swiss"] and "rund um Zürich" in z["headline"]
    b = radar.build(radar.from_cookie(None))
    assert "Dreiländereck" in b["headline"] and b["rings"][1]["label"] == "60 km"


def test_radar_cookie_roundtrip_and_tamper():
    v = radar.cookie_value("Bad Bellingen", 47.7319, 7.5466, 30, 120)
    d = radar.from_cookie(v)
    assert d["n"] == "Bad Bellingen" and d["m"] == 120
    assert radar.from_cookie(v[:-2] + "xx")["n"] == "Basel"
    assert not radar.build(d)["swiss"]  # Bad Bellingen is in Germany


def test_ai_base_url():
    assert ai._base({"ai_provider": "anthropic"}) == ai.ANTHROPIC_URL
    assert ai._base({"ai_provider": "openai"}) == ai.OPENAI_URL
    foundry = "https://x.services.ai.azure.com/anthropic/v1/"
    assert ai._base({"ai_provider": "anthropic", "base_url": foundry}) == foundry.rstrip("/")


def test_task_models_and_payload(monkeypatch):
    cfg = {"ai_provider": "anthropic", "ai_model": "claude-sonnet-5-5", "ai_effort": "",
           "letter_model": "claude-opus-5-5", "letter_effort": "high"}
    assert ai.task_model(cfg, "eval") == ("claude-sonnet-5-5", "")
    assert ai.task_model(cfg, "letter") == ("claude-opus-5-5", "high")
    oa = {**cfg, "ai_provider": "openai", "ai_model": "gpt-x"}
    assert ai.task_model(oa, "letter") == ("gpt-x", "high")
    sent = {}

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"content": [{"type": "thinking", "thinking": "…"}, {"type": "text", "text": "ok"}],
                    "stop_reason": "end_turn"}

    def fake_post(url, **kw):
        sent.update(url=url, body=kw["json"])
        return R()

    monkeypatch.setattr(ai.httpx, "post", fake_post)
    assert ai.complete(cfg, "k", "s", "p", model="claude-opus-5-5", effort="high") == "ok"
    assert sent["body"]["output_config"] == {"effort": "high"} and sent["body"]["model"] == "claude-opus-5-5"
    ai.complete(cfg, "k", "s", "p")
    assert "output_config" not in sent["body"]
