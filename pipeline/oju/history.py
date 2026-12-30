"""The 90-day record: every incident Oju has seen, kept across runs.

Live runs add the incidents they group. On first use, and a few days at a time
after that, the past is filled in from the GDELT news index, one day per
request. Those filled-in days come from fewer sources than live days, so they
are marked and the app says so.
"""
from __future__ import annotations

import json
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from . import events as events_mod
from . import news
from .geo import StateLocator
from .http import FetchError

LAGOS = timezone(timedelta(hours=1))
KEEP_DAYS = 95
WINDOW_DAYS = 90
GDELT_GAP_S = 10.0  # GDELT asks for no more than one request every few seconds
GDELT_COOLDOWN_S = 45.0  # after a 429, wait this long and try once more


def lagos_date(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(LAGOS).date().isoformat()


def record(ev: dict, origin: str, lga_of=None) -> dict:
    place = ev.get("place")
    rec = {
        "id": ev["id"],
        "story_ids": ev.get("story_ids", [])[:12],
        "d": lagos_date(ev["first_seen"]),
        "t": ev["first_seen"],
        "title": ev["title"][:200],
        "url": ev["url"],
        "n": ev.get("n_outlets", 1),
        "states": ev["states"],
        "place": {k: place[k] for k in ("name", "lat", "lon", "kind") if k in place} if place else None,
        "lga": None,
        "cats": ev["cats"][:2],
        "sev": ev["sev"],
        "cas": ev.get("casualties") or {},
        "origin": origin,
    }
    if lga_of and place:
        rec["lga"] = lga_of(place["lat"], place["lon"])
    return rec


def lga_finder(lgas_geojson: dict | None):
    """Returns f(lat, lon) -> "Name" using LGA outlines, or None without them."""
    if not lgas_geojson or not lgas_geojson.get("features"):
        return None
    shaped = {"features": [{"properties": {"code": f["properties"]["name"]}, "geometry": f["geometry"]}
                           for f in lgas_geojson["features"] if f.get("properties", {}).get("name")]}
    loc = StateLocator([], shaped)
    return lambda lat, lon: loc.locate(lat, lon)


def merge(archive: list[dict], live_events: list[dict], now: datetime, lga_of=None) -> list[dict]:
    """Current events replace their earlier versions (matched by shared story ids)."""
    fresh = [record(e, "live", lga_of) for e in live_events]
    taken = {sid for r in fresh for sid in r["story_ids"]}
    cutoff = (now.astimezone(LAGOS) - timedelta(days=KEEP_DAYS)).date().isoformat()
    kept = [r for r in archive if r.get("d", "") >= cutoff and not taken.intersection(r.get("story_ids", []))]
    if lga_of:
        for r in kept:
            if r.get("place") and not r.get("lga"):
                r["lga"] = lga_of(r["place"]["lat"], r["place"]["lon"])
    out = kept + fresh
    out.sort(key=lambda r: r["t"], reverse=True)
    return out


def gdelt_day_url(query: str, day: datetime) -> str:
    start = day.astimezone(timezone.utc)
    end = start + timedelta(days=1)
    params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": "250", "sort": "datedesc",
              "startdatetime": start.strftime("%Y%m%d%H%M%S"), "enddatetime": end.strftime("%Y%m%d%H%M%S")}
    return "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(params)


def backfill(archive: list[dict], meta: dict, *, fetcher, gaz, stop_words, place_of, query: str, now: datetime,
             budget_s: float = 420.0, sleep=time.sleep, lga_of=None) -> tuple[list[dict], dict, str]:
    """Fill missing past days from GDELT, newest first, until the time budget runs out."""
    done = set(meta.get("backfilled", []))
    today = now.astimezone(LAGOS).date()
    wanted = [(today - timedelta(days=i)) for i in range(1, WINDOW_DAYS + 1)]
    todo = [d for d in wanted if d.isoformat() not in done]
    known = {sid for r in archive for sid in r.get("story_ids", [])}
    started = time.monotonic()
    note = ""
    added = 0
    for i, d in enumerate(todo):
        if time.monotonic() - started > budget_s:
            note = "time budget used, continuing next run"
            break
        sleep(GDELT_GAP_S if i else GDELT_GAP_S * 1.5)  # the live GDELT query ran just before
        day = datetime(d.year, d.month, d.day, tzinfo=LAGOS)
        body = None
        for attempt in range(2):
            try:
                body = fetcher(gdelt_day_url(query, day), timeout=40)
                stories = news.parse_gdelt(body, gaz)
                raw = len(json.loads(body).get("articles", []) or [])
                break
            except (FetchError, ValueError) as e:
                body = None
                note = f"stopped at {d}: {e}"[:160]
                if attempt == 0 and ("429" in str(e) or "limit" in str(e).lower()):
                    sleep(GDELT_COOLDOWN_S)
                    continue
                break
        if body is None:
            break
        note = ""
        # Keep only what was published that Lagos day; GDELT dates are crawl times.
        stories = [s for s in stories if s.get("local", True) and lagos_date(s["published"]) == d.isoformat()
                   and not known.intersection([s["id"]])]
        day_events = events_mod.cluster(stories, stop_words, place_of=place_of)
        for ev in day_events:
            archive.append(record(ev, "backfill", lga_of))
            added += 1
        print(f"    backfill {d}: {raw} articles, {len(stories)} kept, {len(day_events)} incidents")
        done.add(d.isoformat())
    meta = {**meta, "backfilled": sorted(done)}
    archive.sort(key=lambda r: r["t"], reverse=True)
    remaining = len([d for d in wanted if d.isoformat() not in done])
    return archive, meta, note or (f"added {added} incidents; {remaining} days left" if remaining else f"added {added} incidents; complete")


def summarize(archive: list[dict], state_codes: list[str], meta: dict, now: datetime) -> dict:
    """Daily counts per state for the last 90 days, plus totals and the 30-day change."""
    today = now.astimezone(LAGOS).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(WINDOW_DAYS - 1, -1, -1)]
    index = {d: i for i, d in enumerate(dates)}
    keys = ("n", "s3", "k", "a")

    def blank():
        return {k: [0] * len(dates) for k in keys}

    per = {c: blank() for c in state_codes}
    nat = blank()
    lgas: dict[str, dict[str, dict]] = {c: {} for c in state_codes}
    cats: dict[str, dict[str, int]] = {c: {} for c in state_codes}
    live_days = set()
    # One massacre is often reported many times: first counts, then rising
    # tolls, then reactions ("governor visits", "groups demand"). Records in the
    # same state and place within two weeks form a chain; a chain counts as one
    # incident, and its toll counts once, at its highest figure. Small tolls
    # with no place are too common to chain, so only a place or a toll of 10 or
    # more links records.
    chains: dict[tuple, dict] = {}
    for r in sorted(archive, key=lambda r: r.get("t", "")):
        i = index.get(r.get("d"))
        if i is None or r.get("sev", 0) <= 0:
            continue
        cas = {k: v for k, v in (r.get("cas") or {}).items() if v <= events_mod.MAX_SINGLE_INCIDENT}
        killed, abducted = cas.get("killed", 0), cas.get("abducted", 0)
        spot = r.get("lga") or (r.get("place") or {}).get("name") or "-"
        reaction = bool(events_mod.REACTION.search(r.get("title", "")))
        count_n = 1
        if (killed or abducted) and r.get("states") and (spot != "-" or max(killed, abducted) >= 10):
            day = datetime.fromisoformat(r["d"])
            key = (r["states"][0], spot)
            ch = chains.get(key)
            if ch and (day - ch["last"]).days <= 14:
                count_n = 0
                add_k, add_a = max(0, killed - ch["k"]), max(0, abducted - ch["a"])
                ch.update(k=max(ch["k"], killed), a=max(ch["a"], abducted), last=day)
                killed, abducted = add_k, add_a
            else:
                chains[key] = {"k": killed, "a": abducted, "last": day}
                if reaction:
                    count_n = 1  # a reaction can be the only report of an incident
        elif reaction and not (killed or abducted):
            count_n = 0  # commentary with no incident detail
        if r.get("origin") == "live":
            live_days.add(r["d"])
        vals = {"n": count_n, "s3": count_n if r["sev"] >= 3 else 0, "k": killed, "a": abducted}
        if not count_n and not (killed or abducted):
            continue
        if r.get("states"):
            for k in keys:
                nat[k][i] += vals[k]  # national totals count only incidents placed in Nigeria
        for c in r.get("states", []):
            if c not in per:
                continue
            for k in keys:
                per[c][k][i] += vals[k]
            if r.get("lga"):
                row = lgas[c].setdefault(r["lga"], {"name": r["lga"], "n": 0, "k": 0, "a": 0})
                row["n"] += vals["n"]
                row["k"] += vals["k"]
                row["a"] += vals["a"]
            for cat in r.get("cats", [])[:1]:
                cats[c][cat] = cats[c].get(cat, 0) + vals["n"]

    def totals(series):
        n = series["n"]
        last30, prev30 = sum(n[-30:]), sum(n[-60:-30])
        change = None if prev30 == 0 else round(100 * (last30 - prev30) / prev30)
        return {"n": sum(n), "s3": sum(series["s3"]), "k": sum(series["k"]), "a": sum(series["a"]),
                "last30": last30, "prev30": prev30, "change30": change}

    backfilled = set(meta.get("backfilled", []))
    coverage = ["live" if d in live_days else ("backfill" if d in backfilled else "none") for d in dates]
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "dates": dates,
        "coverage": coverage,
        "national": {**nat, "totals": totals(nat)},
        "states": {c: {**per[c], "totals": totals(per[c]),
                       "lgas": sorted(lgas[c].values(), key=lambda r: (-r["n"], -r["k"]))[:8],
                       "cats": dict(sorted(cats[c].items(), key=lambda kv: -kv[1]))}
                   for c in state_codes},
        "live_since": meta.get("live_since"),
    }


def load(path) -> tuple[list, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("events", []), data.get("meta", {})
    except (OSError, ValueError):
        return [], {}


# ---------------------------------------------------------------- filling the past from newsroom archives

def wp_url(base: str, keyword: str, after: str, before: str, page: int) -> str:
    params = {"search": keyword, "after": after, "before": before, "per_page": "100", "page": str(page),
              "orderby": "date", "order": "desc", "_fields": "link,title,date_gmt,excerpt"}
    return f"{base.rstrip('/')}/wp-json/wp/v2/posts?" + urllib.parse.urlencode(params)


def parse_wp(body: bytes, source: str, gaz) -> list[dict]:
    data = json.loads(body)
    if not isinstance(data, list):
        raise ValueError(str(data.get("message") if isinstance(data, dict) else data)[:120])
    out = []
    for p in data:
        title = (p.get("title") or {}).get("rendered", "") if isinstance(p.get("title"), dict) else str(p.get("title") or "")
        excerpt = (p.get("excerpt") or {}).get("rendered", "") if isinstance(p.get("excerpt"), dict) else ""
        when = p.get("date_gmt")
        published = news.parse_date(when + "Z" if when and not when.endswith("Z") else when)
        story = news.make_story(gaz, title=title, url=p.get("link", ""), source=source, published=published,
                                summary=excerpt, origin="archive")
        if story and story["sev"] > 0 and story["local"]:
            out.append(story)
    return out


def backfill_wp(staging: list[dict], meta: dict, *, fetcher, gaz, config: dict, now: datetime,
                budget_s: float = 300.0, sleep=time.sleep) -> tuple[list[dict], dict, str]:
    """Fetch past incident stories from WordPress newsrooms, a few queries per run."""
    start = (now.astimezone(LAGOS) - timedelta(days=WINDOW_DAYS)).date()
    live_since = meta.get("live_since") or now.astimezone(LAGOS).date().isoformat()
    after = datetime(start.year, start.month, start.day, tzinfo=LAGOS).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    ls = datetime.fromisoformat(live_since).replace(tzinfo=LAGOS)
    before = (ls + timedelta(days=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    done = set(meta.get("wp_done", []))
    failed = dict(meta.get("wp_failed", {}))
    have = {s["id"] for s in staging}
    started = time.monotonic()
    requests = 0
    note = ""
    out_of_time = False
    for outlet in config["outlets"]:
        name = outlet["name"]
        for kw in config["keywords"]:
            if out_of_time or failed.get(name, 0) >= 2:
                break  # a newsroom that refused twice is not asked again
            key = f"{name}|{kw}"
            if key in done:
                continue
            ok = True
            for page in range(1, config.get("pages", 3) + 1):
                if time.monotonic() - started > budget_s:
                    out_of_time = True
                    break
                if requests:
                    sleep(1.5)
                requests += 1
                try:
                    body = fetcher(wp_url(outlet["base"], kw, after, before, page), timeout=30,
                                   headers={"Accept": "application/json"})
                    rows = parse_wp(body, name, gaz)
                except (FetchError, ValueError) as e:
                    msg = str(e)
                    if page > 1 and ("400" in msg or "invalid_page" in msg):
                        break  # past the last page
                    failed[name] = failed.get(name, 0) + 1
                    note = f"{name}: {msg}"[:160]
                    ok = False
                    break
                for st in rows:
                    if st["id"] not in have:
                        have.add(st["id"])
                        staging.append(st)
                if len(json.loads(body)) < 100:
                    break
            if ok and not out_of_time:
                done.add(key)
        if out_of_time:
            break
    if out_of_time:
        note = "time budget used, continuing next run"
    kws = config["keywords"]
    total = len(config["outlets"]) * len(kws)
    complete = all(failed.get(o["name"], 0) >= 2 or all(f"{o['name']}|{k}" in done for k in kws) for o in config["outlets"])
    meta = {**meta, "wp_done": sorted(done), "wp_failed": failed, "wp_complete": complete}
    return staging, meta, note or f"{len(staging)} past stories from {len(done)}/{total} searches"


def rebuild_backfill(archive: list[dict], staging: list[dict], meta: dict, *, stop_words, place_of, lga_of=None) -> tuple[list[dict], dict]:
    """Regroup every past story into incidents and swap them in for the old filled-in ones."""
    live = [r for r in archive if r.get("origin") == "live"]
    live_ids = {sid for r in live for sid in r.get("story_ids", [])}
    live_since = meta.get("live_since", "9999")
    pool = [s for s in staging if s["id"] not in live_ids and lagos_date(s["published"]) < live_since]
    filled = [record(ev, "backfill", lga_of) for ev in events_mod.cluster(pool, stop_words, place_of=place_of)]
    days = sorted({r["d"] for r in filled})
    if meta.get("wp_complete") and days:
        first = min(days)
        d0 = datetime.fromisoformat(first).date()
        end = datetime.fromisoformat(live_since).date()
        meta = {**meta, "backfilled": [(d0 + timedelta(days=i)).isoformat() for i in range((end - d0).days)]}
    out = live + filled
    out.sort(key=lambda r: r["t"], reverse=True)
    return out, meta
