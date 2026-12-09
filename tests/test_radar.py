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
