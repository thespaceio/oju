"""Place names for Nigeria and a matcher that tags text with the states it mentions.

Matching is deliberately conservative. A wrong state on the map is worse than a
story that only shows in the national feed, so ambiguous words ("Niger",
"Delta", "Rivers", "Plateau") only count with "State" after them or through a
town in that state.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

AMBIGUOUS_STATE_NAMES = {"Niger", "Delta", "Rivers", "Plateau"}

# LGA names that are ordinary English words, common personal names, foreign
# places, or shared with another state's better known town.
LGA_STOPLIST = {
    "Brass", "Logo", "Awe", "Bali", "Zing", "Toro", "Mani", "Sabon Gari", "Central",
    "Municipal", "Garki", "Patani", "Isoko North", "Isoko South", "Oshimili North",
    "Ifelodun", "Irepodun", "Surulere", "Nasarawa", "Obi", "Bassa", "Zango", "Mashi",
    # common surnames that would place stories about people on the wrong map
    "Ojo", "Rabah", "Bosso", "Shani", "Ningi", "Wamba", "Kaura", "Danja", "Sanga", "Shira",
}

# Phrases removed before matching because they name regions, not states.
REGION_PHRASES = [
    r"Niger Delta", r"Niger Republic", r"Republic of Niger", r"River Niger", r"Niger River",
    r"Lake Chad", r"Jos Plateau",
]


@dataclass
class State:
    code: str
    name: str
    capital: str
    lat: float
    lon: float
    zone: str
    towns: list[str] = field(default_factory=list)


def load_states(path: Path | None = None) -> list[State]:
    raw = json.loads((path or DATA / "states.json").read_text(encoding="utf-8"))
    return [State(**s) for s in raw]


def load_lgas(path: Path | None = None) -> list[dict]:
    raw = json.loads((path or DATA / "lgas_source.json").read_text(encoding="utf-8"))
    return [
        {"name": r["name"], "state": r["state"], "lat": r["coordinates"]["lat"], "lon": r["coordinates"]["lng"]}
        for r in raw
    ]


def _state_code_by_name(states: list[State]) -> dict[str, str]:
    out = {s.name: s.code for s in states}
    out["FCT"] = "FC"
    out["Federal Capital Territory"] = "FC"
    return out


class Gazetteer:
    def __init__(self, states: list[State] | None = None, lgas: list[dict] | None = None):
        self.states = states or load_states()
        self.by_code = {s.code: s for s in self.states}
        name_to_code = _state_code_by_name(self.states)
        self.lgas = lgas if lgas is not None else load_lgas()

        terms: dict[str, set[str]] = {}

        def add(term: str, code: str):
            term = term.strip()
            if len(term) >= 3:
                terms.setdefault(term, set()).add(code)

        for s in self.states:
            if s.code == "FC":
                add("Federal Capital Territory", s.code)
                add("FCT", s.code)
                add("Abuja", s.code)
            else:
                add(f"{s.name} State", s.code)
                if s.name not in AMBIGUOUS_STATE_NAMES:
                    add(s.name, s.code)
            add(s.capital, s.code)
            for town in s.towns:
                add(town, s.code)

        # LGA names that are unique to one state and safe to match.
        counts: dict[str, int] = {}
        for lga in self.lgas:
            counts[lga["name"]] = counts.get(lga["name"], 0) + 1
        for lga in self.lgas:
            name = lga["name"]
            code = name_to_code.get(lga["state"])
            if not code or counts[name] > 1 or name in LGA_STOPLIST or len(name) < 5:
                continue
            if name in name_to_code or name.split()[0] in AMBIGUOUS_STATE_NAMES:
                continue
            add(name, code)

        # Terms claimed by more than one state are dropped entirely.
        self.terms = {t: next(iter(c)) for t, c in terms.items() if len(c) == 1}
        ordered = sorted(self.terms, key=len, reverse=True)
        self._pattern = re.compile(
            r"(?<![\w-])(" + "|".join(re.escape(t) for t in ordered) + r")(?![\w-])"
        )
        self._regions = re.compile("|".join(REGION_PHRASES))

    def tag(self, text: str, limit: int = 3) -> list[str]:
        """Return state codes mentioned in text, in order of first mention."""
        if not text:
            return []
        cleaned = self._regions.sub(" ", text)
        found: list[str] = []
        for m in self._pattern.finditer(cleaned):
            code = self.terms[m.group(1)]
            if code not in found:
                found.append(code)
        # A long list of states usually means a national roundup, not an incident.
        if len(found) > limit:
            return []
        return found

    def lga_index(self, locator=None, max_km: float = 250.0) -> list[dict]:
        """Fallback list of areas for contacts when OpenStreetMap places are unavailable.

        The LGA dataset's coordinates are approximate and some are wrong, so an
        LGA is kept only if its point lands in (or near) its own state. Extra
        towns are not included because they have no coordinates of their own.
        """
        from .geo import haversine_km

        name_to_code = _state_code_by_name(self.states)
        out = []
        for lga in self.lgas:
            code = name_to_code.get(lga["state"])
            st = self.by_code.get(code)
            if not st:
                continue
            if locator is not None and locator.exact:
                if locator.locate(lga["lat"], lga["lon"]) != code:
                    continue
            elif haversine_km(lga["lat"], lga["lon"], st.lat, st.lon) > max_km:
                continue
            out.append({"n": lga["name"], "s": code, "lat": round(lga["lat"], 4), "lon": round(lga["lon"], 4), "k": "lga"})
        for st in self.states:
            out.append({"n": st.capital, "s": st.code, "lat": st.lat, "lon": st.lon, "k": "city"})
        seen, uniq = set(), []
        for a in out:
            key = (a["n"].lower(), a["s"])
            if key not in seen:
                seen.add(key)
                uniq.append(a)
        uniq.sort(key=lambda o: (o["s"], o["n"]))
        return uniq
