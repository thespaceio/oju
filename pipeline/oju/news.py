"""Reads Nigerian newsroom RSS feeds and the GDELT DOC API into one list of stories."""
from __future__ import annotations

import hashlib
import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .classify import classify
from .gazetteer import Gazetteer

NS = {
    "media": "http://search.yahoo.com/mrss/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/elements/1.1/",
}
TAG_RE = re.compile(r"<[^>]+>")
IMG_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.IGNORECASE)
SPACE_RE = re.compile(r"\s+")
TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid", "amp"}
SUMMARY_CHARS = 220
NIGERIA_RX = re.compile(r"\bNigeria|\bNaija\b|\bFG\b|Federal Government|\bNPF\b|\bNEMA\b|\bFRSC\b|\bNCDC\b|\bDHQ\b|Tinubu")


def clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(TAG_RE.sub(" ", raw))
    text = SPACE_RE.sub(" ", text).strip()
    # WordPress feeds end summaries with "The post X appeared first on Y."
    text = re.sub(r"\s*The post .{0,200} appeared first on .{0,80}\.?$", "", text)
    return text


def shorten(text: str, limit: int = SUMMARY_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "…"


def safe_url(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return url


def normalize_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url.strip())
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k.lower() not in TRACKING]
    path = parts.path.rstrip("/") or "/"
    if path.endswith("/amp"):
        path = path[:-4] or "/"
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    return urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(query), ""))


def story_id(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode()).hexdigest()[:16]


def title_key(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return " ".join(w for w in words if len(w) > 2)[:80]


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        dt = None
    if dt is None:
        for fmt in ("%Y%m%dT%H%M%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _image_from_item(item: ET.Element, html_blob: str) -> str | None:
    for path in ("media:content", "media:thumbnail"):
        for el in item.findall(path, NS):
            url = el.get("url")
            medium = (el.get("medium") or el.get("type") or "image").lower()
            if url and ("image" in medium or medium == "image"):
                return safe_url(url)
    enc = item.find("enclosure")
    if enc is not None and (enc.get("type") or "").startswith("image"):
        return safe_url(enc.get("url"))
    m = IMG_RE.search(html_blob or "")
    return safe_url(html.unescape(m.group(1))) if m else None


def make_story(gaz: Gazetteer, *, title: str, url: str, source: str, published: datetime | None,
               summary: str = "", image: str | None = None, origin: str = "rss") -> dict | None:
    url = safe_url(url)
    title = clean_text(title)
    if not url or not title:
        return None
    summary = shorten(clean_text(summary))
    verdict = classify(title, summary)
    states = gaz.tag(f"{title}. {summary}")
    return {
        "id": story_id(url),
        "title": title[:240],
        "url": url,
        "source": source,
        "origin": origin,
        "published": (published or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "image": safe_url(image),
        "summary": summary,
        "cats": list(verdict.categories),
        "sev": verdict.severity,
        "why": list(verdict.reasons),
        "states": states,
        "local": bool(states) or bool(NIGERIA_RX.search(f"{title} {summary}")),
    }


def parse_rss(body: bytes, source_name: str, gaz: Gazetteer) -> list[dict]:
    root = ET.fromstring(body)
    stories = []
    items = root.findall("./channel/item") or root.findall("atom:entry", NS)
    for item in items:
        title = item.findtext("title") or item.findtext("atom:title", namespaces=NS)
        link = item.findtext("link")
        if not link:
            el = item.find("atom:link", NS)
            link = el.get("href") if el is not None else None
        published = parse_date(item.findtext("pubDate") or item.findtext("dc:date", namespaces=NS)
                               or item.findtext("atom:updated", namespaces=NS))
        desc = item.findtext("description") or item.findtext("atom:summary", namespaces=NS) or ""
        content = item.findtext("content:encoded", namespaces=NS) or ""
        image = _image_from_item(item, content or desc)
        story = make_story(gaz, title=title or "", url=link or "", source=source_name, published=published,
                           summary=desc or content, image=image)
        if story:
            stories.append(story)
    return stories


def gdelt_url(query: str, timespan: str = "24h", maxrecords: int = 250) -> str:
    params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": str(maxrecords),
              "timespan": timespan, "sort": "datedesc"}
    return "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(params)


def parse_gdelt(body: bytes, gaz: Gazetteer) -> list[dict]:
    text = body.decode("utf-8", "replace").strip()
    if not text.startswith("{"):
        # GDELT answers rate limits and bad queries with plain text.
        raise ValueError(text[:160] or "empty response")
    data = json.loads(text)
    stories = []
    for art in data.get("articles", []) or []:
        if (art.get("language") or "English") != "English":
            continue  # the keyword rules only read English
        story = make_story(gaz, title=art.get("title", ""), url=art.get("url", ""),
                           source=art.get("domain") or "GDELT", published=parse_date(art.get("seendate")),
                           image=art.get("socialimage") or None, origin="gdelt")
        if story:
            stories.append(story)
    return stories


def merge_stories(*groups: list[dict], previous: list[dict] | None = None, keep_hours: int = 48,
                  now: datetime | None = None, limit: int = 600) -> list[dict]:
    """Deduplicate by URL and by near-identical headline, newest first.

    RSS copies win over GDELT copies of the same story because they carry the
    publisher's own summary and image.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=keep_hours)
    by_id: dict[str, dict] = {}
    by_title: dict[str, str] = {}
    ordered = [s for g in groups for s in g] + list(previous or [])
    for s in ordered:
        try:
            published = datetime.fromisoformat(s["published"])
        except (KeyError, ValueError):
            continue
        if published < cutoff or published > now + timedelta(hours=2):
            continue
        key = title_key(s["title"])
        existing_id = by_id.get(s["id"]) and s["id"] or by_title.get(key)
        if existing_id:
            current = by_id[existing_id]
            if current.get("origin") == "gdelt" and s.get("origin") == "rss":
                by_id[existing_id] = {**s, "id": existing_id}
            elif not current.get("image") and s.get("image"):
                current["image"] = s["image"]
            continue
        by_id[s["id"]] = s
        if key:
            by_title[key] = s["id"]
    stories = sorted(by_id.values(), key=lambda s: s["published"], reverse=True)
    return stories[:limit]
