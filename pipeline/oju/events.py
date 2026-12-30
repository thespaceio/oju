"""Turns many stories into fewer events.

Four newsrooms reporting one attack should count once. Stories join the same
event when they share a state and a category, are close in time, use enough of
the same distinctive words, and don't disagree on the death toll. Each event
keeps every source, so "reported by 4 outlets" works as a light check that
the incident really happened.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "dozen": 12, "hundred": 100,
}
NUM = r"(\d{1,4}(?:,\d{3})?|" + "|".join(NUMBER_WORDS) + r")"
WHO = r"(?:\s+(?:more\s+)?(?:[a-z'-]+\s+){0,3}?)?"

CASUALTY_PATTERNS = {
    "killed": [rf"\b{NUM}{WHO}(?:killed|dead|die[sd]?|murdered|slain|lose lives|lost their lives|burnt to death|feared dead)\b",
               rf"\bkill(?:s|ed|ing)?\s+{NUM}\b", rf"\bdeath toll (?:rises|climbs|hits) to {NUM}\b",
               rf"\b{NUM}\s+(?:deaths|bodies|corpses)\b"],
    "abducted": [rf"\b{NUM}{WHO}(?:abducted|kidnapped|taken hostage)\b", rf"\b(?:abduct|kidnap)(?:s|ed|ing)?\s+{NUM}\b"],
    "injured": [rf"\b{NUM}{WHO}(?:injured|wounded|hospitali[sz]ed)\b", rf"\binjur(?:es|ed|ing)\s+{NUM}\b"],
    "missing": [rf"\b{NUM}{WHO}missing\b"],
}
CASUALTY_RX = {k: [re.compile(p, re.IGNORECASE) for p in v] for k, v in CASUALTY_PATTERNS.items()}

# Words that appear in most incident headlines and say nothing about which incident it is.
GENERIC = set("""
the and for with from into over after amid near again fresh new latest breaking update video photos says said
kill kills killed killing dead death deaths die dies died attack attacks attacked attackers community communities
state people persons residents villagers police army troops soldiers govt government gov governor
nigeria nigerian how why what who when where many several scores others two three four five six seven eight nine ten
gunmen bandits suspected armed group men women children report reports reported reveals confirms confirm
local area lga village town city road highway also amp news
""".split())
STEM = {"herdsmen": "herder", "herders": "herder", "herdsman": "herder", "kidnappers": "kidnap", "kidnapped": "kidnap",
        "abducted": "abduct", "abducts": "abduct", "abduction": "abduct", "crashes": "crash", "crashed": "crash"}

MAX_GAP = timedelta(hours=36)


def _num(token: str) -> int | None:
    token = token.lower().replace(",", "")
    if token.isdigit():
        return int(token)
    return NUMBER_WORDS.get(token)


# Above this, a number is almost always a yearly or cumulative total
# ("over 1,000 killed this year", "Lassa fever: 288 deaths"), not one incident.
MAX_SINGLE_INCIDENT = 200
CUMULATIVE = re.compile(r"\b(?:this year|so far|since (?:january|the start)|in \d{4}|records?|recorded|cumulative|total of|toll for|"
                        r"in (?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve) (?:months|weeks|years)|annually|yearly)\b", re.I)
# Reaction and follow-up headlines repeat a toll that was reported first elsewhere.
REACTION = re.compile(r"\b(?:demands?|urges?|calls? for|condemns?|condoles?|mourns?|visits?|sends?|reacts?|questions?|"
                      r"blames?|accuses?|cries out|buries|buried|burial|vows?|tasks?|appeals?|commiserates?|sympathi[sz]es?)\b", re.I)


def casualties(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    if CUMULATIVE.search(text or ""):
        return out
    for kind, patterns in CASUALTY_RX.items():
        best = 0
        for rx in patterns:
            for m in rx.finditer(text or ""):
                token = m.group(1).replace(",", "")
                n = _num(m.group(1))
                if token.isdigit() and len(token) == 4 and 1900 <= n <= 2100:
                    continue  # a year, not a count
                if n and n <= MAX_SINGLE_INCIDENT:
                    best = max(best, n)
        if best:
            out[kind] = best
    return out


def tokens(text: str, stop: set[str]) -> set[str]:
    words = re.findall(r"[a-z0-9']+", (text or "").lower())
    out = set()
    for w in words:
        w = w.strip("'")
        if len(w) < 3 and not w.isdigit():
            continue
        w = str(NUMBER_WORDS[w]) if w in NUMBER_WORDS else STEM.get(w, w)
        if w in GENERIC or w in stop:
            continue
        out.add(w)
    return out


def same_event(a: dict, b: dict) -> bool:
    if set(a["states"]) != set(b["states"]) and not (set(a["states"]) & set(b["states"])):
        return False
    if not set(a["cats"][:1]) & set(b["cats"]):
        return False
    ka, kb = a["_kill"], b["_kill"]
    shared = a["_tok"] & b["_tok"]
    same_place = bool(a.get("_place") and b.get("_place") and a["_place"]["name"] == b["_place"]["name"])
    words = {w for w in shared if not w.isdigit()}
    if ka and kb and ka != kb and not (same_place and words):
        return False  # different tolls are different incidents, unless the toll changed at the same place
    small = min(len(a["_tok"]), len(b["_tok"])) or 1
    if len(shared) >= 2 and len(shared) / small >= 0.5:
        return True
    # Follow-up stories ("black box recovered", "survivor dies") name the same
    # place and share at least one distinctive word with the first report.
    if same_place and words:
        return True
    if ka and ka == kb:
        # The same toll in the same state and category within a day and a half
        # is very likely the same incident once it is not a small number, or
        # when the headlines share another word.
        if ka >= 5 or len(shared) >= 2:
            return True
    return False


def cluster(stories: list[dict], stop_words: set[str], place_of=None) -> list[dict]:
    """Group incident stories (sev > 0, about Nigeria) into events, newest first."""
    pool = []
    for s in stories:
        if s.get("sev", 0) <= 0 or not s.get("local", True):
            continue
        text = f"{s['title']}. {s.get('summary', '')}"
        cas = casualties(text)
        pool.append({**s, "_t": datetime.fromisoformat(s["published"]), "_tok": tokens(s["title"], stop_words),
                     "_kill": cas.get("killed"), "_cas": cas,
                     "_place": place_of(text, s["states"]) if place_of else None})
    pool.sort(key=lambda s: s["_t"])

    groups: list[list[dict]] = []
    for s in pool:
        home = None
        for g in reversed(groups):
            if s["_t"] - g[-1]["_t"] > MAX_GAP and s["_t"] - g[0]["_t"] > MAX_GAP:
                continue
            if any(same_event(s, other) for other in g):
                home = g
                break
        if home is None:
            groups.append([s])
        else:
            home.append(s)

    events = []
    for g in groups:
        first = g[0]
        lead = max(g, key=lambda s: (s["sev"], s.get("origin") == "rss", bool(s.get("image")), -s["_t"].timestamp()))
        cas: dict[str, int] = {}
        for s in g:
            for k, v in s["_cas"].items():
                cas[k] = max(cas.get(k, 0), v)
        place = next((s["_place"] for s in g if s["_place"]), None)
        states = []
        for s in g:
            for c in s["states"]:
                if c not in states:
                    states.append(c)
        cats = []
        for s in g:
            for c in s["cats"]:
                if c not in cats:
                    cats.append(c)
        outlets = []
        seen = set()
        for s in sorted(g, key=lambda s: s["_t"]):
            if s["source"] not in seen:
                seen.add(s["source"])
                outlets.append({"source": s["source"], "url": s["url"], "title": s["title"], "published": s["published"]})
        events.append({
            "id": "ev-" + hashlib.sha1(first["id"].encode()).hexdigest()[:12],
            "story_ids": [s["id"] for s in g],
            "title": lead["title"],
            "summary": lead.get("summary", ""),
            "url": lead["url"],
            "image": next((s["image"] for s in [lead, *g] if s.get("image")), None),
            "cats": cats,
            "sev": max(s["sev"] for s in g),
            "states": states[:3],
            "place": place,
            "casualties": cas,
            "first_seen": first["published"],
            "last_seen": max(s["published"] for s in g),
            "outlets": outlets,
            "n_outlets": len(outlets),
        })
    events.sort(key=lambda e: e["last_seen"], reverse=True)
    return events


def casualty_text(cas: dict[str, int]) -> str:
    parts = []
    for kind, word in (("killed", "killed"), ("abducted", "abducted"), ("injured", "injured"), ("missing", "missing")):
        if cas.get(kind):
            parts.append(f"{cas[kind]} {word}")
    return ", ".join(parts)
