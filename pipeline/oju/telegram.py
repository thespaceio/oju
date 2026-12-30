"""Posts new serious events to a Telegram channel.

Each run sends only events it hasn't sent before (tracked by story id across
runs through the previous live.json), at most a handful per run, so a backlog
or a first run never floods the channel.
"""
from __future__ import annotations

import html
import json
import urllib.parse
from datetime import datetime, timedelta

from .classify import CATEGORIES
from .events import casualty_text

MAX_PER_RUN = 8
FRESH_HOURS = 6


def hashtag(text: str) -> str:
    return "#" + "".join(w.capitalize() for w in text.replace("&", " ").replace(",", " ").split() if w.isalnum())


def format_event(ev: dict, state_names: dict[str, str], site_url: str) -> str:
    level = "🔴" if ev["sev"] >= 3 else "🟠"
    where = ev["place"]["name"] + ", " if ev.get("place") else ""
    states = ", ".join(state_names.get(c, c) for c in ev["states"])
    cat = CATEGORIES.get(ev["cats"][0], ev["cats"][0]) if ev["cats"] else "Incident"
    lines = [f"{level} <b>{html.escape(where + states)}</b> · {html.escape(cat)}"]
    cas = casualty_text(ev.get("casualties") or {})
    if cas:
        lines.append(f"<b>{html.escape(cas)}</b>")
    lines.append(html.escape(ev["title"]))
    outlets = [o["source"] for o in ev["outlets"]]
    shown = ", ".join(outlets[:3]) + (f" and {len(outlets) - 3} more" if len(outlets) > 3 else "")
    lines.append(f'Reported by <a href="{html.escape(ev["url"], quote=True)}">{html.escape(shown)}</a>')
    tags = [hashtag(state_names.get(c, c)) for c in ev["states"]] + [hashtag(cat)]
    lines.append(" ".join(tags) + f'  ·  <a href="{html.escape(site_url, quote=True)}#{ev["states"][0] if ev["states"] else ""}">Oju map</a>')
    return "\n".join(lines)


def pick_new(events: list[dict], already: set[str], now: datetime) -> list[dict]:
    fresh_cutoff = now - timedelta(hours=FRESH_HOURS)
    picked = []
    for ev in sorted(events, key=lambda e: e["first_seen"]):
        if ev["sev"] < 2 or not ev["states"]:
            continue
        if any(sid in already for sid in ev["story_ids"]):
            continue
        if datetime.fromisoformat(ev["last_seen"]) < fresh_cutoff:
            continue
        picked.append(ev)
    return picked[-MAX_PER_RUN:]


def send(fetcher, token: str, chat_id: str, text: str) -> None:
    body = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    resp = json.loads(fetcher(f"https://api.telegram.org/bot{token}/sendMessage", data=body, timeout=20,
                              headers={"Content-Type": "application/x-www-form-urlencoded"}))
    if not resp.get("ok"):
        raise ValueError(resp.get("description", "Telegram refused the message"))
