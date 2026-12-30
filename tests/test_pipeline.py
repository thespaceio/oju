import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from oju import build as build_mod  # noqa: E402
from oju import news, sources  # noqa: E402
from oju.classify import classify  # noqa: E402
from oju.gazetteer import Gazetteer  # noqa: E402
from oju.geo import StateLocator, haversine_km, simplify_line  # noqa: E402
from oju.http import FetchError  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def gaz():
    return Gazetteer()


def box(code, w, s, e, n):
    return {"type": "Feature", "properties": {"code": code},
            "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}}


BOUNDARIES = {"type": "FeatureCollection", "features": [
    box("LA", 2.7, 6.3, 4.4, 6.8), box("FC", 6.7, 8.4, 7.6, 9.4), box("NI", 3.5, 8.3, 7.5, 11.5),
    box("ZA", 5.5, 11.0, 7.5, 13.2), box("BO", 11.5, 10.0, 14.7, 13.7)]}


# --- gazetteer ---------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Gunmen kill three in Zamfara community", ["ZA"]),
    ("Traffic gridlock on Third Mainland Bridge", ["LA"]),
    ("Floods hit Mokwa as Niger State counts losses", ["NI"]),
    ("Militants threaten Niger Delta pipelines", []),
    ("Troops repel attack near Niger Republic border", []),
    ("Explosion rocks Rivers State facility", ["RI"]),
    ("Residents of the rivers fled", []),
    ("Clashes in Katsina-Ala leave many dead", ["BE"]),
    ("Kano and Kaduna governors meet in Abuja", ["KN", "KD", "FC"]),
    ("Students protest in Ibadan, Lagos, Kano, Enugu over fees", []),  # roundup, too many states
    ("Bandits attack Birnin Gwari travellers", ["KD"]),
    ("Jos residents flee", ["PL"]),
    ("Mr Ojo wins award", []),  # surname, not the Lagos LGA
    ("Bandits strike Kaura Namoda again", ["ZA"]),
])
def test_tag(gaz, text, expected):
    assert gaz.tag(text) == expected


def test_lga_fallback_drops_far_points(gaz):
    areas = gaz.lga_index()
    assert {a["s"] for a in areas} == {s.code for s in gaz.states}
    assert any(a["n"] == "Ibadan" and a["s"] == "OY" for a in areas)  # capitals always present
    by_code = {s.code: s for s in gaz.states}
    for a in areas:
        st = by_code[a["s"]]
        assert haversine_km(a["lat"], a["lon"], st.lat, st.lon) <= 250


def test_overpass_areas(gaz):
    st = [{"code": s.code, "lat": s.lat, "lon": s.lon} for s in gaz.states]
    areas = sources.parse_overpass_areas((FIX / "overpass_areas.json").read_bytes(), StateLocator(st, BOUNDARIES))
    names = {(a["n"], a["s"], a["k"]) for a in areas}
    assert ("Lekki", "LA", "suburb") in names and ("Wuse", "FC", "neighbourhood") in names
    assert ("Ikeja", "LA", "lga") in names and ("Ikeja", "LA", "suburb") not in names  # LGA outranks suburb
    assert not any(a["n"] == "Paris" for a in areas)
    assert ("Too small", "FC", "village") in names


# --- classifier --------------------------------------------------------------

@pytest.mark.parametrize("title,cat,sev", [
    ("Gunmen kill three, abduct 10 in Zamfara", "security", 3),
    ("Fire guts Lagos market", "fire", 2),
    ("Tanker explosion kills 12 on Lagos-Ibadan expressway", "accident", 3),
    ("Cholera outbreak: NCDC confirms cases in Borno", "health", 2),
    ("NLC begins nationwide strike over minimum wage", "unrest", 1),
    ("National grid collapse plunges states into blackout", "infrastructure", 1),
    ("EFCC arrests 40 suspected fraudsters in Ibadan", "cyber", 1),
    ("Floods displace thousands in Kogi", "flood", 3),
    ("Gunmen attack village in Kebbi", "security", 2),
    ("Herders attack farmers in Benue, kill 10", "security", 3),
    ("Heavy traffic on Third Mainland Bridge", "traffic", 1),
])
def test_classify(title, cat, sev):
    v = classify(title)
    assert v.primary == cat
    assert v.severity == sev
    assert v.reasons


@pytest.mark.parametrize("title", [
    "Super Eagles striker fires warning ahead of AFCON",
    "Senate passes budget after long debate",
    "Naira gains against dollar at official market",
    "Governor attacks opposition over defection",
    "Ceasefire talks resume",
    "Okorocha attacks Uzodimma over Imo roads",
    "Bird strike disrupts United Nigeria Airlines flight",
    "Trafficked baby rescued in Kano",
    "2027 Budget analysis: procedural erosion",
])
def test_not_incidents(title):
    assert classify(title).severity == 0


# --- news parsing ------------------------------------------------------------

def test_parse_rss(gaz):
    items = news.parse_rss((FIX / "rss_punch.xml").read_bytes(), "Punch", gaz)
    by_title = {i["title"]: i for i in items}
    zam = by_title["Gunmen kill three, abduct 10 in Zamfara community"]
    assert zam["states"] == ["ZA"] and zam["sev"] == 3
    assert zam["image"].startswith("https://cdn.punchng.com/")
    assert "appeared first" not in zam["summary"]
    market = by_title["Fire guts Lagos market, traders count losses"]
    assert market["image"] == "https://cdn.punchng.com/market.jpg"
    assert market["states"] == ["LA"]
    assert by_title["Militants threaten Niger Delta pipelines"]["states"] == []
    assert zam["local"] and not by_title["Super Eagles striker fires warning ahead of AFCON"]["states"]
    # unsafe or empty entries never make it through
    assert all(i["url"].startswith("https://") for i in items)
    assert len(items) == 6


def test_parse_gdelt_and_merge(gaz):
    rss = news.parse_rss((FIX / "rss_punch.xml").read_bytes(), "Punch", gaz)
    gd = news.parse_gdelt((FIX / "gdelt.json").read_bytes(), gaz)
    assert gd[0]["published"] == "2026-12-30T08:15:00+00:00"
    merged = news.merge_stories(rss, gd, now=NOW)
    urls = [s["url"] for s in merged]
    assert len(urls) == len(set(news.normalize_url(u) for u in urls))
    market = [s for s in merged if s["title"].startswith("Fire guts Lagos")]
    assert len(market) == 1 and market[0]["origin"] == "rss"
    assert not any(s["title"] == "Old story from last week" for s in merged)  # older than 48 h
    assert [s["published"] for s in merged] == sorted((s["published"] for s in merged), reverse=True)


def test_gdelt_text_error_is_reported(gaz):
    with pytest.raises(ValueError):
        news.parse_gdelt(b"Please limit requests to one every 5 seconds", gaz)


def test_normalize_url_strips_tracking():
    a = news.normalize_url("https://www.punchng.com/story/?utm_source=x&id=2")
    b = news.normalize_url("https://punchng.com/story?id=2")
    assert a == b


# --- other sources -----------------------------------------------------------

def _weather_payload(n):
    return json.dumps([{"current": {"temperature_2m": 30 + i % 5, "apparent_temperature": 33, "relative_humidity_2m": 40,
                                    "precipitation": 0, "weather_code": 95 if i == 0 else 1, "wind_speed_10m": 8,
                                    "visibility": 1500 if i == 1 else 24000, "time": "2026-12-30T12:00"},
                        "daily": {"temperature_2m_max": [41 if i == 2 else 34], "temperature_2m_min": [20],
                                  "precipitation_sum": [45 if i == 3 else 0], "precipitation_probability_max": [10]}}
                       for i in range(n)]).encode()


def test_weather(gaz):
    w = sources.parse_weather(_weather_payload(len(gaz.states)), gaz.states)
    codes = [s.code for s in gaz.states]
    assert w[codes[0]]["flags"] == ["thunderstorm"]
    assert "poor visibility (haze or fog)" in w[codes[1]]["flags"]
    assert w[codes[2]]["flags"] == ["extreme heat"]
    assert w[codes[3]]["flags"] == ["heavy rain expected"]
    with pytest.raises(ValueError):
        sources.parse_weather(_weather_payload(3), gaz.states)


def test_firms_exact_and_fallback(gaz):
    st = [{"code": s.code, "lat": s.lat, "lon": s.lon} for s in gaz.states]
    exact = sources.parse_firms((FIX / "firms.csv").read_bytes(), StateLocator(st, BOUNDARIES))
    assert [f[2] for f in exact] == ["NI", "ZA"]  # low confidence and Niger Republic dropped
    assert exact[1][3] == "2026-12-30T12:45:00Z"
    approx = sources.parse_firms((FIX / "firms.csv").read_bytes(), StateLocator(st))
    assert approx[0][2] == "NI"


def test_gdacs(gaz):
    st = [{"code": s.code, "lat": s.lat, "lon": s.lon} for s in gaz.states]
    d = sources.parse_gdacs((FIX / "gdacs.json").read_bytes(), StateLocator(st, BOUNDARIES))
    assert len(d) == 1 and d[0]["level"] == "orange" and d[0]["state"] == "NI"
    assert sources.parse_gdacs(b"", StateLocator(st)) == []


def test_radar(gaz):
    o = sources.parse_radar_outages((FIX / "radar.json").read_bytes(), gaz)
    assert o[0]["ongoing"] and o[0]["states"] == ["LA", "OG"] and o[0]["networks"] == ["MTN Nigeria"]


def test_overpass(gaz):
    st = [{"code": s.code, "lat": s.lat, "lon": s.lon} for s in gaz.states]
    per = sources.parse_overpass((FIX / "overpass.json").read_bytes(), StateLocator(st, BOUNDARIES))
    assert set(per) == {"LA", "FC"}
    police = per["LA"][-1] if per["LA"][-1][0] == "police" else per["LA"][0]
    assert police[4] == "+234 803 000 0000"
    assert per["FC"][0][0] == "fire" and per["FC"][0][1] == ""


# --- geometry ----------------------------------------------------------------

def test_haversine_lagos_abuja():
    assert 520 < haversine_km(6.5244, 3.3792, 9.0579, 7.4951) < 540


def test_simplify_keeps_ends():
    pts = [(0, 0), (1, 0.001), (2, 0), (3, 5), (4, 0)]
    out = simplify_line(pts, 0.01)
    assert out[0] == (0, 0) and out[-1] == (4, 0) and (1, 0.001) not in out


# --- whole build -------------------------------------------------------------

class FakeNet:
    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append(url)
        for key in self.fail:
            if key in url:
                raise FetchError("HTTP 403")
        if "punchng.com" in url:
            return (FIX / "rss_punch.xml").read_bytes()
        if "gdeltproject" in url:
            return (FIX / "gdelt.json").read_bytes()
        if "open-meteo" in url:
            return _weather_payload(37)
        if "firms" in url:
            return (FIX / "firms.csv").read_bytes()
        if "gdacs" in url:
            return (FIX / "gdacs.json").read_bytes()
        if "cloudflare.com" in url:
            assert kw["headers"]["Authorization"] == "Bearer t0k3n"
            return (FIX / "radar.json").read_bytes()
        if "api.telegram.org" in url:
            self.sent = getattr(self, "sent", []) + [kw["data"]]
            return b'{"ok": true}'
        if "overpass" in url:
            if b"place" in (kw.get("data") or b""):
                return (FIX / "overpass_areas.json").read_bytes()
            return (FIX / "overpass.json").read_bytes()
        raise FetchError("HTTP 404")


def test_build_end_to_end(tmp_path):
    (tmp_path / "states.geojson").write_text(json.dumps(BOUNDARIES))
    net = FakeNet(fail=["vanguardngr"])
    live = build_mod.build(tmp_path, fetcher=net, env={"FIRMS_MAP_KEY": "k", "CLOUDFLARE_RADAR_TOKEN": "t0k3n"}, now=NOW)
    status = {s["id"]: s for s in live["sources"]}
    assert status["rss-punch"]["status"] == "ok"
    assert status["rss-vanguard"]["status"] == "error" and "403" in status["rss-vanguard"]["note"]
    assert status["radar"]["status"] == "ok" and status["osm"]["status"] == "ok"
    za = live["states"]["ZA"]
    assert za["level"] == "alert" and za["fires"] == 1
    assert live["states"]["LA"]["level"] == "alert"  # ongoing outage
    assert live["states"]["NI"]["level"] == "alert"  # orange GDACS flood
    assert any("GDACS orange" in r for r in live["states"]["NI"]["reasons"])
    assert live["boundaries"] == "exact"
    for name in ("live.json", "states.json", "areas.json", "hotlines.json", "places/LA.json", "places/meta.json"):
        assert (tmp_path / name).exists(), name
    # second run reuses places and carries stories forward
    net2 = FakeNet(fail=["punchng", "gdelt"])
    live2 = build_mod.build(tmp_path, fetcher=net2, env={}, now=NOW)
    assert not any("overpass" in c for c in net2.calls)
    assert {s["id"] for s in live2["stories"]} >= {s["id"] for s in live["stories"] if s["origin"] == "rss"}
    status2 = {s["id"]: s for s in live2["sources"]}
    assert status2["firms"]["status"] == "skipped" and status2["radar"]["status"] == "skipped"


def test_build_writes_nothing_secret(tmp_path):
    live = build_mod.build(tmp_path, fetcher=FakeNet(), env={"FIRMS_MAP_KEY": "SECRETKEY123", "OJU_SKIP_PLACES": "1"}, now=NOW)
    blob = (tmp_path / "live.json").read_text()
    assert "SECRETKEY123" not in blob
    assert live["sources"]


def test_events_and_telegram_in_build(tmp_path):
    (tmp_path / "states.geojson").write_text(json.dumps(BOUNDARIES))
    env = {"OJU_SKIP_PLACES": "1", "TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "@oju_test"}
    first = build_mod.build(tmp_path, fetcher=FakeNet(), env=env, now=NOW)
    status = {s["id"]: s for s in first["sources"]}
    assert status["telegram"]["status"] == "skipped" and "first run" in status["telegram"]["note"]
    assert first["events"] and first["alerted"]
    assert all(e["n_outlets"] >= 1 and e["sev"] > 0 for e in first["events"])
    market = [e for e in first["events"] if e["title"].startswith("Fire guts Lagos")]
    assert len(market) == 1  # Punch RSS and the GDELT copy are one event

    # A new incident appears on the next run and is sent exactly once.
    (tmp_path / "live.json").write_text(json.dumps({**first, "stories": first["stories"]}))
    class More(FakeNet):
        def __call__(self, url, **kw):
            if "dailytrust" in url:
                return (b'<rss><channel><item><title>Bandits kill 6, abduct 20 in Kebbi village</title>'
                        b'<link>https://dailytrust.com/kebbi-attack</link><pubDate>Wed, 30 Dec 2026 11:30:00 +0000</pubDate>'
                        b'</item></channel></rss>')
            return super().__call__(url, **kw)
    net = More()
    second = build_mod.build(tmp_path, fetcher=net, env=env, now=NOW)
    status = {s["id"]: s for s in second["sources"]}
    assert status["telegram"]["status"] == "ok" and status["telegram"]["count"] == 1, status["telegram"]
    assert b"Kebbi" in net.sent[0] and b"123%3Aabc" not in net.sent[0]
    (tmp_path / "live.json").write_text(json.dumps(second))
    third = build_mod.build(tmp_path, fetcher=More(), env=env, now=NOW)
    assert {s["id"]: s for s in third["sources"]}["telegram"]["count"] == 0
