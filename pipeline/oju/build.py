"""Collects every source and writes the JSON files the web app reads.

Run: python -m oju.build --out web/data
Each source is optional. A failure is recorded in live.json under "sources"
and the rest of the build carries on, so the map is never blank because one
newsroom's feed was down.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import news, sources
from .classify import CATEGORIES, classify
from .gazetteer import DATA, Gazetteer
from .geo import StateLocator
from .http import FetchError, SourceStatus, fetch

Fetcher = Callable[..., bytes]
INCIDENT_WEIGHT = {1: 1, 2: 2, 3: 4}
PLACES_MAX_AGE_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def collect_news(gaz: Gazetteer, fetcher: Fetcher, statuses: list, previous: list, now: datetime) -> list[dict]:
    feeds = json.loads((DATA / "feeds.json").read_text(encoding="utf-8"))
    groups = []
    for feed in feeds["rss"]:
        st = SourceStatus(f"rss-{feed['id']}", feed["name"], feed["url"])
        try:
            items = news.parse_rss(fetcher(feed["url"], timeout=25), feed["name"], gaz)
            groups.append(items)
            st.ok(len(items))
        except (FetchError, ValueError, Exception) as e:  # noqa: BLE001 - every feed failure is recorded
            st.error(f"{type(e).__name__}: {e}")
        statuses.append(st)

    g = feeds["gdelt"]
    url = news.gdelt_url(g["query"], g["timespan"], g["maxrecords"])
    st = SourceStatus("gdelt", "GDELT news index", "https://api.gdeltproject.org/api/v2/doc/doc")
    try:
        try:
            body = fetcher(url, timeout=40)
        except FetchError as e:
            if "429" not in str(e) or fetcher is not fetch:
                raise
            time.sleep(12)  # GDELT asks for one request every few seconds per IP
            body = fetcher(url, timeout=40)
        items = news.parse_gdelt(body, gaz)
        groups.append(items)
        st.ok(len(items))
    except Exception as e:  # noqa: BLE001
        st.error(f"{type(e).__name__}: {e}")
    statuses.append(st)

    # Rules improve over time, so older stories are re-read with today's rules.
    refreshed = []
    for s in previous or []:
        if not isinstance(s, dict) or not s.get("title") or not s.get("url"):
            continue
        v = classify(s["title"], s.get("summary", ""))
        states = gaz.tag(f"{s['title']}. {s.get('summary', '')}")
        refreshed.append({**s, "cats": list(v.categories), "sev": v.severity, "why": list(v.reasons), "states": states,
                          "local": bool(states) or bool(news.NIGERIA_RX.search(f"{s['title']} {s.get('summary', '')}"))})
    return news.merge_stories(*groups, previous=refreshed, now=now)


def summarize_states(gaz: Gazetteer, stories: list[dict], weather: dict, fires: list, disasters: list,
                     outages: list, now: datetime) -> dict[str, dict]:
    out: dict[str, dict] = {}
    day_ago = now - timedelta(hours=24)
    half_day = now - timedelta(hours=12)
    for st in gaz.states:
        out[st.code] = {"counts": {}, "score": 0.0, "deaths": 0, "latest": None, "fires": 0,
                        "disasters": [], "outages": [], "reasons": []}
    for s in stories:
        if s["sev"] <= 0:
            continue
        published = datetime.fromisoformat(s["published"])
        if published < day_ago:
            continue
        weight = INCIDENT_WEIGHT[s["sev"]] * (1.0 if published >= half_day else 0.5)
        for code in s["states"]:
            box = out[code]
            for c in s["cats"]:
                box["counts"][c] = box["counts"].get(c, 0) + 1
            box["score"] += weight
            if s["sev"] == 3 and published >= half_day:
                box["deaths"] += 1
            box["latest"] = max(box["latest"] or s["published"], s["published"])
    for f in fires:
        out[f[2]]["fires"] += 1
    for d in disasters:
        # Green wildfire alerts repeat what the satellite fire layer shows and
        # are routine in the dry season, so they don't change a state's level.
        if d.get("state") in out and not (d.get("type") == "WF" and d.get("level") == "green"):
            out[d["state"]]["disasters"].append(d["id"])
    for o in outages:
        for code in o.get("states") or []:
            out[code]["outages"].append(o["id"])

    by_id_disaster = {d["id"]: d for d in disasters}
    by_id_outage = {o["id"]: o for o in outages}
    for code, box in out.items():
        reasons = []
        level = "calm"
        incident_total = sum(box["counts"].values())
        if incident_total:
            top = sorted(box["counts"].items(), key=lambda kv: -kv[1])[:3]
            parts = ", ".join(f"{n} {CATEGORIES[c].lower()}" for c, n in top)
            reasons.append(f"News in the last 24 hours: {parts}")
        if box["deaths"]:
            reasons.append(f"{box['deaths']} report{'s' if box['deaths'] > 1 else ''} of deaths, injuries or abductions in the last 12 hours")
        w = weather.get(code) or {}
        for flag in w.get("flags", []):
            reasons.append(f"Weather: {flag}")
        severe_disaster = any(by_id_disaster[i]["level"] in ("orange", "red") for i in box["disasters"])
        for i in box["disasters"]:
            reasons.append(f"GDACS {by_id_disaster[i]['level']} alert: {by_id_disaster[i]['name']}")
        ongoing_outage = any(by_id_outage[i]["ongoing"] for i in box["outages"])
        if box["outages"]:
            reasons.append("Internet disruption reported" + (" and still ongoing" if ongoing_outage else ""))

        if box["deaths"] or box["score"] >= 8 or severe_disaster or ongoing_outage:
            level = "alert"
        elif box["score"] >= 2 or w.get("flags") or box["disasters"] or box["outages"]:
            level = "watch"
        box["level"] = level
        box["score"] = round(box["score"], 1)
        box["reasons"] = reasons
        box["weather"] = w or None
    return out


def build(out_dir: Path, fetcher: Fetcher = fetch, env: dict | None = None, now: datetime | None = None) -> dict:
    env = dict(os.environ if env is None else env)
    now = now or _now()
    out_dir = Path(out_dir)
    boundaries = _load_json(out_dir / "states.geojson")
    gaz = Gazetteer()
    locator = StateLocator([{"code": s.code, "lat": s.lat, "lon": s.lon} for s in gaz.states], boundaries)
    statuses: list[SourceStatus] = []

    previous = None
    prev_url = env.get("OJU_PREVIOUS_URL")
    if prev_url:
        try:
            previous = json.loads(fetcher(prev_url, timeout=20))
        except Exception:  # noqa: BLE001 - first run, or the site is down
            previous = None
    if previous is None:
        previous = _load_json(out_dir / "live.json")
    prev_stories = (previous or {}).get("stories", []) if isinstance(previous, dict) else []

    stories = collect_news(gaz, fetcher, statuses, prev_stories, now)

    weather: dict = {}
    st = SourceStatus("weather", "Open-Meteo weather", "https://open-meteo.com/")
    try:
        weather = sources.parse_weather(fetcher(sources.weather_url(gaz.states), timeout=30), gaz.states)
        st.ok(len(weather))
    except Exception as e:  # noqa: BLE001
        st.error(f"{type(e).__name__}: {e}")
    statuses.append(st)

    fires: list = []
    st = SourceStatus("firms", "NASA FIRMS satellite fire detections", "https://firms.modaps.eosdis.nasa.gov/")
    if env.get("FIRMS_MAP_KEY"):
        try:
            fires = sources.parse_firms(fetcher(sources.firms_url(env["FIRMS_MAP_KEY"]), timeout=40), locator)
            st.ok(len(fires), "" if locator.exact else "state assigned by nearest capital (no boundaries yet)")
        except Exception as e:  # noqa: BLE001
            st.error(f"{type(e).__name__}: {e}")
    else:
        st.skip("FIRMS_MAP_KEY not set")
    statuses.append(st)

    disasters: list = []
    st = SourceStatus("gdacs", "GDACS disaster alerts", "https://www.gdacs.org/")
    try:
        disasters = sources.parse_gdacs(fetcher(sources.gdacs_url(now), timeout=30), locator)
        st.ok(len(disasters))
    except Exception as e:  # noqa: BLE001
        st.error(f"{type(e).__name__}: {e}")
    statuses.append(st)

    outages: list = []
    st = SourceStatus("radar", "Cloudflare Radar internet outages", "https://radar.cloudflare.com/outage-center")
    if env.get("CLOUDFLARE_RADAR_TOKEN"):
        try:
            body = fetcher(sources.radar_outages_url(), timeout=30,
                           headers={"Authorization": f"Bearer {env['CLOUDFLARE_RADAR_TOKEN']}"})
            outages = sources.parse_radar_outages(body, gaz)
            st.ok(len(outages))
        except Exception as e:  # noqa: BLE001
            st.error(f"{type(e).__name__}: {e}")
    else:
        st.skip("CLOUDFLARE_RADAR_TOKEN not set")
    statuses.append(st)

    places_meta = _load_json(out_dir / "places" / "meta.json") or {}
    st = SourceStatus("osm", "OpenStreetMap police, hospitals and fire stations", "https://www.openstreetmap.org/")
    fresh = False
    if places_meta.get("generated_at"):
        age = now - datetime.fromisoformat(places_meta["generated_at"])
        fresh = age < timedelta(days=PLACES_MAX_AGE_DAYS)
    if env.get("OJU_SKIP_PLACES") or fresh:
        st.skip("using copy from " + places_meta.get("generated_at", "never")) if places_meta else st.skip("disabled")
        st.count = places_meta.get("count", 0)
    else:
        try:
            body = fetcher("https://overpass-api.de/api/interpreter", timeout=300,
                           data=("data=" + urllib.parse.quote(sources.OVERPASS_QUERY)).encode())
            per_state = sources.parse_overpass(body, locator)
            if fetcher is fetch:
                time.sleep(5)  # be polite to the shared Overpass server
            try:
                body = fetcher("https://overpass-api.de/api/interpreter", timeout=300,
                               data=("data=" + urllib.parse.quote(sources.AREAS_QUERY)).encode())
                areas = sources.parse_overpass_areas(body, locator)
                if len(areas) >= 200:
                    _write_json(out_dir / "places" / "areas.json", areas)
            except Exception as e:  # noqa: BLE001 - places still count as ok
                st.note = f"areas failed: {type(e).__name__}: {e}"[:200]
            total = 0
            for code, rows in per_state.items():
                _write_json(out_dir / "places" / f"{code}.json", rows)
                total += len(rows)
            places_meta = {"generated_at": now.isoformat(timespec="seconds"), "count": total,
                           "by_state": {k: len(v) for k, v in per_state.items()}, "exact": locator.exact}
            _write_json(out_dir / "places" / "meta.json", places_meta)
            st.ok(total, st.note)
        except Exception as e:  # noqa: BLE001
            st.error(f"{type(e).__name__}: {e}")
    statuses.append(st)
    osm_areas = _load_json(out_dir / "places" / "areas.json")

    summary = summarize_states(gaz, stories, weather, fires, disasters, outages, now)
    live = {
        "generated_at": now.isoformat(timespec="seconds"),
        "boundaries": "exact" if locator.exact else "approximate",
        "categories": CATEGORIES,
        "sources": [s.to_dict() for s in statuses],
        "states": summary,
        "stories": stories,
        "fires": fires,
        "disasters": disasters,
        "outages": outages,
        "areas_source": "openstreetmap" if osm_areas else "lga-dataset",
    }
    _write_json(out_dir / "live.json", live)

    states_meta = [{"code": s.code, "name": s.name, "capital": s.capital, "lat": s.lat, "lon": s.lon, "zone": s.zone}
                   for s in gaz.states]
    _write_json(out_dir / "states.json", states_meta)
    _write_json(out_dir / "areas.json", osm_areas if osm_areas else gaz.lga_index(locator))
    _write_json(out_dir / "hotlines.json", json.loads((DATA / "hotlines.json").read_text(encoding="utf-8")))
    return live


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Oju's live data files")
    ap.add_argument("--out", default="web/data", type=Path)
    args = ap.parse_args(argv)
    t0 = time.time()
    live = build(args.out)
    print(f"Built {args.out / 'live.json'} in {time.time() - t0:.1f}s")
    print(f"  boundaries: {live['boundaries']}")
    for s in live["sources"]:
        print(f"  {s['status']:8} {s['count']:5}  {s['name']}  {s['note']}")
    levels = {}
    for code, box in live["states"].items():
        levels.setdefault(box["level"], []).append(code)
    print("  states:", {k: len(v) for k, v in levels.items()}, "alert:", ",".join(sorted(levels.get("alert", []))))
    incidents = sum(1 for s in live["stories"] if s["sev"] > 0)
    print(f"  stories: {len(live['stories'])} ({incidents} incidents, "
          f"{sum(1 for s in live['stories'] if s['sev'] > 0 and s['states'])} placed on a state)")
    print(f"  areas for contacts: {live.get('areas_source')}")
    for d in live["disasters"][:15]:
        print(f"  gdacs {d['level']:6} {d['type']} {d['state'] or '--'} {d['name']} ({d['from']} to {d['to']})")
    for lvl in ("alert", "watch"):
        for code in sorted(levels.get(lvl, [])):
            print(f"  {lvl.upper()} {code}: {' | '.join(live['states'][code]['reasons'])}")
    for s in [x for x in live["stories"] if x["sev"] > 0][:40]:
        print(f"  sev{s['sev']} {'L' if s['local'] else 'F'} {','.join(s['states']) or '--':8} {'/'.join(s['cats']):22} {s['source'][:14]:14} {s['title'][:90]}")
    ok = sum(1 for s in live["sources"] if s["status"] == "ok")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
