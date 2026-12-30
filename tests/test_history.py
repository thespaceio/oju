import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from oju import history  # noqa: E402
from oju.gazetteer import Gazetteer, state_stop_words  # noqa: E402

NOW = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)
GAZ = Gazetteer()


def ev(i, first_seen, states=("BE",), sev=3, killed=0, story_ids=None, place=None):
    return {"id": f"ev-{i}", "story_ids": story_ids or [f"s{i}"], "title": f"Incident {i}", "url": f"https://x.ng/{i}",
            "n_outlets": 1, "states": list(states), "place": place, "cats": ["security"], "sev": sev,
            "casualties": {"killed": killed} if killed else {}, "first_seen": first_seen, "last_seen": first_seen}


def test_merge_replaces_updated_events_and_prunes():
    old = [history.record(ev(1, "2026-12-29T10:00:00+00:00", killed=3), "live"),
           history.record(ev(2, "2026-08-01T10:00:00+00:00"), "live")]
    updated = ev(9, "2026-12-29T10:00:00+00:00", killed=7, story_ids=["s1", "s9"])
    out = history.merge(old, [updated], NOW)
    assert [r["id"] for r in out] == ["ev-9"]  # ev-1 replaced, ev-2 older than 95 days dropped
    assert out[0]["cas"]["killed"] == 7 and out[0]["d"] == "2026-12-29"


def test_lagos_date_crosses_midnight():
    assert history.lagos_date("2026-12-29T23:30:00+00:00") == "2026-12-30"


def test_summary_counts_and_change():
    recs = []
    for d in range(1, 31):  # one Benue incident every day for the last 30 days
        recs.append(history.record(ev(d, (NOW - timedelta(days=d)).isoformat(), killed=2), "live"))
    for d in range(31, 46):  # one every day for half of the 30 days before that
        recs.append(history.record(ev(100 + d, (NOW - timedelta(days=d)).isoformat()), "backfill"))
    s = history.summarize(recs, ["BE", "LA"], {"backfilled": []}, NOW)
    assert len(s["dates"]) == 90 and s["dates"][-1] == "2026-12-30"
    t = s["states"]["BE"]["totals"]
    assert t["n"] == 45 and t["k"] == 60 and t["last30"] == 29 and t["prev30"] == 16 and t["change30"] == 81
    assert s["states"]["LA"]["totals"]["n"] == 0 and s["states"]["LA"]["totals"]["change30"] is None
    assert s["coverage"][-2] == "live"
    assert s["national"]["totals"]["n"] == 45


def test_lga_finder_and_ranking():
    lgas = {"features": [{"properties": {"name": "Guma", "state": "BE"},
                          "geometry": {"type": "Polygon", "coordinates": [[[8.3, 7.7], [8.8, 7.7], [8.8, 8.1], [8.3, 8.1], [8.3, 7.7]]]}}]}
    find = history.lga_finder(lgas)
    assert find(7.88, 8.45) == "Guma" and find(6.5, 3.4) is None
    place = {"name": "Yelwata", "lat": 7.88, "lon": 8.45, "kind": "village"}
    recs = [history.record(ev(i, (NOW - timedelta(days=i)).isoformat(), killed=i, place=place), "live", find) for i in range(1, 4)]
    s = history.summarize(recs, ["BE"], {}, NOW)
    assert s["states"]["BE"]["lgas"][0] == {"name": "Guma", "n": 3, "k": 6, "a": 0}


def test_backfill_fills_days_and_stops_on_rate_limit():
    from oju.http import FetchError

    calls = []

    def fetcher(url, **kw):
        q = parse_qs(urlsplit(url).query)
        day = datetime.strptime(q["startdatetime"][0], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc) + timedelta(hours=2)
        calls.append(day.date())
        if len(calls) in (4, 5):  # refused, and refused again after the cool-down
            raise FetchError("HTTP 429")
        seen = day.strftime("%Y%m%dT%H%M%SZ")
        return json.dumps({"articles": [
            {"url": f"https://punchng.com/{seen}", "title": f"Gunmen kill 4 in Zamfara village {seen}", "seendate": seen,
             "domain": "punchng.com", "language": "English"},
            {"url": f"https://example.fr/{seen}", "title": "Attaque au Nigeria", "seendate": seen, "domain": "x.fr", "language": "French"},
        ]}).encode()

    archive, meta, note = history.backfill([], {}, fetcher=fetcher, gaz=GAZ, stop_words=state_stop_words(GAZ),
                                           place_of=None, query="q", now=NOW, sleep=lambda s: None)
    assert len(meta["backfilled"]) == 3 and "429" in note
    assert len(archive) == 3 and all(r["origin"] == "backfill" and r["states"] == ["ZA"] for r in archive)
    assert meta["backfilled"][-1] == "2026-12-29"  # newest days first
    # next run carries on from where it stopped
    calls.clear()
    archive, meta, note = history.backfill(archive, meta, fetcher=lambda u, **k: b'{"articles": []}', gaz=GAZ,
                                           stop_words=state_stop_words(GAZ), place_of=None, query="q", now=NOW, sleep=lambda s: None)
    assert len(meta["backfilled"]) == 90 and note.endswith("complete")
