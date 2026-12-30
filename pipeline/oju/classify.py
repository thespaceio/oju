"""Sorts a headline into incident categories with a severity from 0 to 3.

0 means "not an incident" (politics, sport, business) and never colours the map.
1 is worth knowing, 2 is a live problem, 3 means people were hurt or killed, or
an event like an explosion or abduction. The rules are keyword based and easy
to read on purpose, so anyone can see why a story was flagged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CATEGORIES = {
    "security": "Security",
    "accident": "Accidents",
    "fire": "Fire",
    "flood": "Flood and weather",
    "health": "Health",
    "unrest": "Protests and strikes",
    "infrastructure": "Power, fuel and network",
    "cyber": "Scams and cyber",
    "traffic": "Traffic and roads",
}


def _rx(*words: str) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(words) + r")", re.IGNORECASE)


RULES: list[tuple[str, re.Pattern, int]] = [
    ("security", _rx(r"gunm[ae]n", r"bandits?\b", r"kidnap", r"abduct", r"insurgen", r"boko haram", r"iswap",
                     r"lakurawa", r"terroris", r"militia", r"jihadi", r"shot dead", r"ambush", r"cult(?:ists?)? clash",
                     r"armed robber", r"suicide bomb", r"\bied\b", r"bomb(?:ing|ed|s)?\b", r"airstrike", r"herd(?:ers?|smen|sman)\b.{0,30}\b(?:attack|clash|kill|invade|raid)", r"armed (?:men|herders|herdsmen|bandits|robbers|youths)\b",
                     r"massacre", r"beheaded", r"hostage"), 2),
    # "attack" alone is common in politics ("X attacks Y"), so it only counts
    # as security next to words about violence; see WEAK_SECURITY below.
    ("accident", _rx(r"crash(?:es|ed)?\b", r"accident", r"collision", r"tanker", r"capsiz", r"boat mishap",
                     r"building collapse", r"collapsed building", r"building collapses", r"derail", r"plane crash",
                     r"auto crash", r"lone crash", r"multiple crash"), 2),
    ("fire", _rx(r"fire outbreak", r"fire guts", r"fire razes", r"fire destroys", r"fire engulfs", r"inferno",
                 r"blaze", r"gutted by fire", r"razed", r"market fire", r"fire incident", r"tanker explosion",
                 r"gas explosion", r"pipeline (?:fire|explosion)"), 2),
    ("flood", _rx(r"flood(?:s|ing|ed)?\b", r"rainstorm", r"windstorm", r"heavy rain", r"downpour",
                  r"heatwave", r"heat wave", r"nimet", r"dam (?:release|overflow)", r"gully erosion",
                  r"erosion (?:menace|site|ravag|threat)"), 2),
    ("health", _rx(r"cholera", r"lassa", r"mpox", r"meningitis", r"diphtheria", r"measles", r"outbreak",
                   r"anthrax", r"yellow fever", r"\bncdc\b", r"epidemic"), 2),
    ("unrest", _rx(r"protest", r"demonstrat", r"\briot", r"strike\b", r"strikes\b", r"industrial action",
                   r"picket", r"shut ?down", r"sit-at-home", r"sit at home"), 1),
    ("infrastructure", _rx(r"blackout", r"grid collapse", r"national grid", r"power outage", r"power cut",
                           r"fuel scarcity", r"fuel queue", r"petrol scarcity", r"network outage",
                           r"service outage", r"disco\b", r"\btcn\b", r"vandali[sz]"), 1),
    ("cyber", _rx(r"hack(?:ed|ers?|ing)?\b", r"data breach", r"breach", r"data leak", r"leaked data", r"ponzi",
                  r"phishing", r"cyber", r"ransomware", r"scam", r"fraudsters?", r"sim swap", r"internet fraud", r"yahoo boys?"), 1),
    ("traffic", _rx(r"gridlock", r"traffic (?:jam|gridlock|congestion|diversion|situation|update|light)", r"heavy traffic",
                    r"road closure", r"closes? (?:road|bridge)", r"diversion",
                    r"lastma", r"\bfrsc\b", r"expressway", r"bridge (?:closure|repair)"), 1),
]

WEAK_SECURITY = _rx(r"attack(?:s|ed|ers)?\b", r"raid(?:s|ed)?\b", r"clash(?:es|ed)?\b")
VIOLENCE = _rx(r"kill", r"dead\b", r"death", r"injur", r"gun", r"armed", r"village", r"community", r"communities",
               r"soldiers", r"troops", r"police", r"militants?", r"bomb", r"herders?", r"herdsmen", r"farmers",
               r"residents", r"church", r"mosque", r"market", r"travellers", r"passengers", r"military", r"camp")

DEATH = _rx(r"kill(?:s|ed|ing)?\b", r"dead\b", r"death", r"dies\b", r"died\b", r"bodies", r"corpses",
            r"casualt", r"injur", r"wounded", r"slain", r"murder", r"lives lost", r"loses? lives")
ESCALATE = _rx(r"kidnap", r"abduct", r"explosion", r"bomb", r"massacre", r"hostage", r"displac",
               r"submerged", r"collapse")

# Phrases that look like incidents but are not.
FALSE_FRIENDS = _rx(r"ceasefire", r"fired (?:as|from|by)", r"under fire", r"opens? fire on (?:critics|opposition)",
                    r"fire(?:s|d)? (?:coach|manager|minister|commissioner)", r"crash course", r"market crash",
                    r"crypto crash", r"stock(?:s)? crash", r"price crash", r"attack(?:s|ed)? (?:critics|opposition|govt|government|tinubu|president|governor|policy|bill)",
                    r"striker", r"goal", r"bird strike", r"human traffick", r"drug traffick", r"traffickers?", r"super eagles", r"falcons", r"afcon", r"premier league", r"fire service")


@dataclass(frozen=True)
class Verdict:
    categories: tuple[str, ...]
    severity: int
    reasons: tuple[str, ...]

    @property
    def primary(self) -> str | None:
        return self.categories[0] if self.categories else None


def classify(title: str, summary: str = "") -> Verdict:
    title = title or ""
    text = f"{title} {summary or ''}"
    cats: list[str] = []
    reasons: list[str] = []
    severity = 0
    masked = FALSE_FRIENDS.sub(" ", text)
    for cat, rx, base in RULES:
        m = rx.search(masked)
        if m:
            cats.append(cat)
            reasons.append(f"{cat}: '{m.group(0).strip()}'")
            severity = max(severity, base)
    if "security" not in cats:
        w = WEAK_SECURITY.search(masked)
        v = VIOLENCE.search(masked) if w else None
        if w and v:
            cats.insert(0, "security")
            reasons.insert(0, f"security: '{w.group(0).strip()}' near '{v.group(0).strip()}'")
            severity = max(severity, 2)
    if not cats:
        return Verdict((), 0, ())
    if any(c in ("security", "accident", "fire", "flood", "health") for c in cats):
        d = DEATH.search(masked) or ESCALATE.search(masked)
        if d:
            severity = 3
            reasons.append(f"severity 3: '{d.group(0).strip()}'")
    return Verdict(tuple(cats), severity, tuple(reasons))
