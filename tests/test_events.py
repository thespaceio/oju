import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from oju import events, news, telegram  # noqa: E402
from oju.gazetteer import Gazetteer, PlaceFinder, state_stop_words  # noqa: E402

NOW = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def gaz():
    return Gazetteer()


def story(gaz, title, source, hour, summary=""):
    return news.make_story(gaz, title=title, url=f"https://{source.lower().replace(' ', '')}.ng/{abs(hash(title))}",
                           source=source, published=NOW.replace(hour=hour), summary=summary)


@pytest.mark.parametrize("text,expected", [
    ("7 Killed, 3 Missing In Fresh Benue Attack", {"killed": 7, "missing": 3}),
    ("Seven killed in fresh attack on Benue community", {"killed": 7}),
    ("Again, armed herders kill 10 in Benue community", {"killed": 10}),
    ("Gunmen abduct 25 worshippers, kill two in Kaduna church", {"abducted": 25, "killed": 2}),
    ("Lassa fever: Nigeria records 288 deaths", {}),  # cumulative, not one incident
    ("Over 1,000 killed in Benue this year, says group", {}),
    ("In 2025 bandits killed farmers", {}),
    ("Road Crashes Kill 72 In Taraba In 10 Months — FRSC", {}),
    ("Bandits kidnap scores in Zamfara", {}),
    ("Tanker explosion: death toll rises to 98", {"killed": 98}),
    ("12 passengers injured as bus crashes", {"injured": 12}),
    ("One-month-old baby rescued", {}),
])
def test_casualties(text, expected):
    assert events.casualties(text) == expected


def test_cluster_merges_same_attack_not_different_tolls(gaz):
    stories = [
        story(gaz, "7 Killed, 3 Missing In Fresh Benue Attack", "Leadership", 9),
        story(gaz, "Seven killed in fresh attack on Benue community", "Punch", 10),
        story(gaz, "Again, armed herders kill 10 in Benue community", "Nigerian Tribune", 11),
        story(gaz, "Again, armed herdsmen kill 10 in Benue community, many injured", "Vanguard", 12),
        story(gaz, "Fire guts Lagos market, traders count losses", "Punch", 8),
        story(gaz, "Senate passes budget", "Punch", 8),
    ]
    evs = events.cluster(stories, state_stop_words(gaz))
    assert len(evs) == 3
    by_toll = {e["casualties"].get("killed"): e for e in evs}
    assert by_toll[7]["n_outlets"] == 2 and by_toll[7]["casualties"]["missing"] == 3
    assert by_toll[10]["n_outlets"] == 2 and by_toll[10]["states"] == ["BE"]
    assert by_toll[None]["cats"][0] == "fire"
    # ids are stable from run to run
    assert [e["id"] for e in evs] == [e["id"] for e in events.cluster(stories, state_stop_words(gaz))]


def test_cluster_keeps_states_apart(gaz):
    stories = [story(gaz, "Gunmen kill three in Zamfara village", "Punch", 9),
               story(gaz, "Gunmen kill three in Katsina village", "Punch", 10)]
    assert len(events.cluster(stories, state_stop_words(gaz))) == 2


def test_place_finder(gaz):
    areas = [{"n": "Yelwata", "s": "BE", "lat": 7.88, "lon": 8.45, "k": "village"},
             {"n": "Guma", "s": "BE", "lat": 7.9, "lon": 8.6, "k": "lga"},
             {"n": "Yelwata", "s": "ZA", "lat": 12.0, "lon": 6.0, "k": "village"},
             {"n": "Lekki", "s": "LA", "lat": 6.45, "lon": 3.47, "k": "suburb"},
             {"n": "Central", "s": "LA", "lat": 6.5, "lon": 3.4, "k": "suburb"}]
    pf = PlaceFinder(areas, gaz)
    hit = pf.find("Herders attack Yelwata in Guma LGA of Benue", ["BE"])
    assert hit["name"] == "Yelwata" and hit["state"] == "BE" and hit["kind"] == "village"
    assert pf.find("Herders attack Yelwata", []) is None  # only inside the story's states
    assert pf.find("Fire in Lekki Phase 1", ["LA"])["name"] == "Lekki"
    assert pf.find("Central bank news", ["LA"]) is None


def test_telegram_pick_and_format(gaz):
    stories = [story(gaz, "Gunmen kill five, abduct 12 in Zamfara village", "Punch", 13),
               story(gaz, "NLC begins strike in Lagos", "Punch", 13)]
    evs = events.cluster(stories, state_stop_words(gaz))
    picked = telegram.pick_new(evs, set(), NOW)
    assert len(picked) == 1  # severity 1 strike is not sent
    msg = telegram.format_event(picked[0], {"ZA": "Zamfara"}, "https://example.org/oju/")
    assert "5 killed, 12 abducted" in msg and "#Zamfara" in msg and "<script" not in msg
    assert telegram.pick_new(evs, set(picked[0]["story_ids"]), NOW) == []


def test_telegram_escapes_html(gaz):
    ev = events.cluster([story(gaz, "Gunmen <b>kill</b> 3 in Kano & flee", "X<script>", 13)], state_stop_words(gaz))[0]
    msg = telegram.format_event(ev, {"KN": "Kano"}, "https://example.org/")
    assert "<script>" not in msg and "&lt;script&gt;" in msg


def test_follow_ups_join_the_first_report(gaz):
    areas = [{"n": "Owerri", "s": "IM", "lat": 5.48, "lon": 7.03, "k": "city"}]
    pf = PlaceFinder(areas, gaz)
    stories = [
        story(gaz, "Plane crash in Owerri kills five", "Punch", 6, "An XEJet aircraft crashed in Owerri, Imo State."),
        story(gaz, "Owerri aircraft crash: death toll rises to four, one survivor", "Daily Trust", 8, "XEJet crash in Owerri, Imo."),
        story(gaz, "Owerri XEJet plane crash: investigators recover black box", "Blueprint", 10, "In Owerri, Imo State."),
        story(gaz, "Sole survivor of XEJet crash dies in Owerri hospital", "Vanguard", 12, "Imo State."),
        story(gaz, "Okorocha blasts Uzodimma over Owerri roads after gunmen attack police in Imo", "Daily Post", 12, ""),
    ]
    evs = events.cluster(stories, state_stop_words(gaz), place_of=pf.find)
    crash = [e for e in evs if e["cats"][0] == "accident"]
    assert len(crash) == 1 and crash[0]["n_outlets"] == 4
    assert crash[0]["place"]["name"] == "Owerri"


def test_politician_surnames_are_not_places(gaz):
    pf = PlaceFinder([{"n": "Kwankwaso", "s": "KN", "lat": 11.8, "lon": 8.2, "k": "village"}], gaz)
    assert pf.find("Kwankwaso accuses Yusuf of betrayal in Kano", ["KN"]) is None
