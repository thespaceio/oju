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

from . import events as events_mod
from . import history, news, sources, telegram
from .classify import CATEGORIES, classify
from .gazetteer import DATA, Gazetteer, PlaceFinder, state_stop_words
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


def summarize_states(gaz: Gazetteer, events: list[dict], weather: dict, fires: list, disasters: list,
                     outages: list, now: datetime) -> dict[str, dict]:
    out: dict[str, dict] = {}
    day_ago = now - timedelta(hours=24)
    half_day = now - timedelta(hours=12)
    for st in gaz.states:
        out[st.code] = {"counts": {}, "score": 0.0, "deaths": 0, "latest": None, "fires": 0, "casualties": {},
                        "disasters": [], "outages": [], "reasons": []}
    for ev in events:
        last = datetime.fromisoformat(ev["last_seen"])
        if last < day_ago:
            continue
        # More outlets make an event a little more certain, never more than double.
        weight = INCIDENT_WEIGHT[ev["sev"]] * (1.0 if last >= half_day else 0.5) * min(2.0, 1 + 0.25 * (ev["n_outlets"] - 1))
        for code in ev["states"]:
            box = out[code]
            for c in ev["cats"][:1]:
                box["counts"][c] = box["counts"].get(c, 0) + 1
            box["score"] += weight
            if ev["sev"] == 3 and last >= half_day:
                box["deaths"] += 1
            for k, v in (ev.get("casualties") or {}).items():
                box["casualties"][k] = box["casualties"].get(k, 0) + v
            box["latest"] = max(box["latest"] or ev["last_seen"], ev["last_seen"])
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
            reasons.append(f"Incidents in the last 24 hours: {parts}")
        if box["deaths"]:
            reasons.append(f"{box['deaths']} incident{'s' if box['deaths'] > 1 else ''} with deaths, injuries or abductions in the last 12 hours")
        if box["casualties"]:
            reasons.append("Reported toll, last 24 hours: " + events_mod.casualty_text(box["casualties"]))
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


def update_history(out_dir: Path, events: list[dict], env: dict, fetcher: Fetcher, gaz: Gazetteer, stop, place_of,
                   lga_of, now: datetime) -> SourceStatus:
    st = SourceStatus("history", "90-day incident record", "https://api.gdeltproject.org/api/v2/doc/doc")
    hdir = out_dir / "history"
    archive, meta = history.load(hdir / "archive.json")
    prev_url = env.get("OJU_PREVIOUS_URL", "")
    if not archive and prev_url.endswith("live.json"):
        try:
            data = json.loads(fetcher(prev_url[: -len("live.json")] + "history/archive.json", timeout=30))
            archive, meta = data.get("events", []), data.get("meta", {})
        except Exception:  # noqa: BLE001 - first run, nothing published yet
            pass
    archive = history.merge(archive, events, now, lga_of)
    meta.setdefault("live_since", now.astimezone(history.LAGOS).date().isoformat())
    note = ""
    staging = _load_json(hdir / "past_stories.json") or []
    if env.get("OJU_BACKFILL", "1") != "0" and not meta.get("wp_complete"):
        config = json.loads((DATA / "feeds.json").read_text(encoding="utf-8"))["wp_backfill"]
        staging, meta, note = history.backfill_wp(
            staging, meta, fetcher=fetcher, gaz=gaz, config=config, now=now,
            budget_s=float(env.get("OJU_BACKFILL_SECONDS", "300")),
            sleep=time.sleep if fetcher is fetch else (lambda _s: None))
        _write_json(hdir / "past_stories.json", staging)
    if staging:
        archive, meta = history.rebuild_backfill(archive, staging, meta, stop_words=stop, place_of=place_of, lga_of=lga_of)
    _write_json(hdir / "archive.json", {"meta": meta, "events": archive})
    _write_json(hdir / "summary.json", history.summarize(archive, [s.code for s in gaz.states], meta, now))
    return st.ok(len(archive), note)


def send_alerts(events: list[dict], previous, env: dict, fetcher: Fetcher, gaz: Gazetteer, now: datetime):
    """Telegram alerts for new serious events. Returns (status, story ids already alerted)."""
    st = SourceStatus("telegram", "Telegram alert channel", "https://telegram.org/")
    prev = previous if isinstance(previous, dict) else {}
    already = set(prev.get("alerted") or [])
    first_run = "alerted" not in prev
    token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    new = telegram.pick_new(events, already, now)
    if not token or not chat:
        st.skip("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set")
    elif first_run:
        st.skip("first run: marking current events as seen instead of sending a backlog")
    else:
        names = {s.code: ("FCT" if s.code == "FC" else s.name) for s in gaz.states}
        site = env.get("OJU_SITE_URL", "https://thespaceio.github.io/oju/")
        sent = 0
        try:
            for ev in new:
                telegram.send(fetcher, token, chat, telegram.format_event(ev, names, site))
                already.update(ev["story_ids"])
                sent += 1
            st.ok(sent)
        except Exception as e:  # noqa: BLE001
            st.error(f"sent {sent}, then {type(e).__name__}: {e}")
    # Everything current counts as seen, so nothing old is sent later; keep the list bounded.
    for ev in events:
        if first_run or not token or ev not in new:
            already.update(ev["story_ids"])
    return st, sorted(already)[-3000:]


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
            if fetcher is fetch:
                time.sleep(5)
            try:
                body = fetcher("https://overpass-api.de/api/interpreter", timeout=300, max_bytes=120 * 1024 * 1024,
                               data=("data=" + urllib.parse.quote(sources.VILLAGES_QUERY)).encode())
                villages = sources.parse_overpass_areas(body, locator)
                if villages:
                    _write_json(out_dir / "places" / "villages.json", [[v["n"], v["s"], v["lat"], v["lon"]] for v in villages])
            except Exception as e:  # noqa: BLE001
                st.note = (st.note + f"; villages failed: {type(e).__name__}: {e}")[:200]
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
    villages = _load_json(out_dir / "places" / "villages.json") or []
    place_rows = (osm_areas or gaz.lga_index(locator)) + [{"n": v[0], "s": v[1], "lat": v[2], "lon": v[3], "k": "village"} for v in villages]
    finder = PlaceFinder(place_rows, gaz)
    stop = state_stop_words(gaz)
    events = events_mod.cluster(stories, stop, place_of=finder.find)
    lga_of = history.lga_finder(_load_json(out_dir / "lgas.geojson"))
    if lga_of:
        for ev in events:
            if ev.get("place"):
                ev["lga"] = lga_of(ev["place"]["lat"], ev["place"]["lon"])
    statuses.append(update_history(out_dir, events, env, fetcher, gaz, stop, finder.find, lga_of, now))

    alert_status, alerted = send_alerts(events, previous, env, fetcher, gaz, now)
    statuses.append(alert_status)

    summary = summarize_states(gaz, events, weather, fires, disasters, outages, now)
    live = {
        "generated_at": now.isoformat(timespec="seconds"),
        "boundaries": "exact" if locator.exact else "approximate",
        "categories": CATEGORIES,
        "sources": [s.to_dict() for s in statuses],
        "states": summary,
        "events": events,
        "stories": stories,
        "alerted": alerted,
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
    tg = env.get("OJU_TELEGRAM_URL", "")
    tomtom = env.get("OJU_TOMTOM_KEY", "").strip()
    _write_json(out_dir / "config.json", {
        "telegram_url": tg if tg.startswith("https://t.me/") else "",
        # A TomTom map key is meant to sit in web pages; restrict it to the site's domain in TomTom's dashboard.
        "tomtom_key": tomtom if tomtom.replace("-", "").isalnum() and len(tomtom) < 100 else "",
    })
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
    summ = _load_json(args.out / "history" / "summary.json") or {}
    if summ:
        cov = summ.get("coverage", [])
        print(f"  90 days: live {cov.count('live')}, filled {cov.count('backfill')}, missing {cov.count('none')}; "
              f"national {summ['national']['totals']}")
        top = sorted(summ["states"].items(), key=lambda kv: -kv[1]["totals"]["n"])[:6]
        print("  most incidents:", ", ".join(f"{c} {v['totals']['n']} ({v['totals']['k']} killed)" for c, v in top))
        arch = (_load_json(args.out / "history" / "archive.json") or {}).get("events", [])
        print(f"  newsroom archive refusals: {(_load_json(args.out / 'history' / 'archive.json') or {}).get('meta', {}).get('wp_failed')}")
        for r in sorted(arch, key=lambda r: -(r.get("cas") or {}).get("killed", 0))[:15]:
            print(f"    toll {(r.get('cas') or {}).get('killed', 0):4} {r['d']} {','.join(r['states'])} {(r.get('place') or {}).get('name', '')[:14]:14} x{r['n']} {r['title'][:90]}")
    for d in live["disasters"][:15]:
        print(f"  gdacs {d['level']:6} {d['type']} {d['state'] or '--'} {d['name']} ({d['from']} to {d['to']})")
    for lvl in ("alert", "watch"):
        for code in sorted(levels.get(lvl, [])):
            print(f"  {lvl.upper()} {code}: {' | '.join(live['states'][code]['reasons'])}")
    print(f"  events: {len(live['events'])} from {sum(len(e['story_ids']) for e in live['events'])} incident stories")
    for e in live["events"][:40]:
        place = (e["place"] or {}).get("name", "")
        print(f"  sev{e['sev']} x{e['n_outlets']} {','.join(e['states']) or '--':6} {place[:16]:16} {'/'.join(e['cats'][:2]):20} "
              f"{events_mod.casualty_text(e['casualties'])[:28]:28} {e['title'][:80]}")
    ok = sum(1 for s in live["sources"] if s["status"] == "ok")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
