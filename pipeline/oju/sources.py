"""Non-news collectors: weather, satellite fires, disasters, internet outages, places."""
from __future__ import annotations

import csv
import io
import json
import urllib.parse
from datetime import datetime, timedelta, timezone

from .geo import NIGERIA_BBOX, StateLocator, in_bbox

# WMO weather interpretation codes used by Open-Meteo.
WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Snow", 73: "Snow", 75: "Snow", 77: "Snow grains", 80: "Rain showers", 81: "Rain showers",
    82: "Violent rain showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm",
    96: "Thunderstorm with hail", 99: "Thunderstorm with hail",
}
# Haze is the real story in Nigeria's dry season; Open-Meteo has no haze code,
# so visibility is requested and used for it.
HEAVY_RAIN_MM = 30.0
EXTREME_HEAT_C = 40.0
POOR_VISIBILITY_M = 2000


def weather_url(states: list) -> str:
    params = {
        "latitude": ",".join(f"{s.lat:.4f}" for s in states),
        "longitude": ",".join(f"{s.lon:.4f}" for s in states),
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,visibility",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max",
        "timezone": "Africa/Lagos",
        "forecast_days": "2",
    }
    return "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)


def parse_weather(body: bytes, states: list) -> dict[str, dict]:
    data = json.loads(body)
    if isinstance(data, dict):
        if data.get("error"):
            raise ValueError(data.get("reason", "Open-Meteo error"))
        data = [data]
    if len(data) != len(states):
        raise ValueError(f"expected {len(states)} locations, got {len(data)}")
    out = {}
    for st, loc in zip(states, data):
        cur = loc.get("current") or {}
        daily = loc.get("daily") or {}

        def first(key):
            vals = daily.get(key) or []
            return vals[0] if vals else None

        code = cur.get("weather_code")
        w = {
            "temp": cur.get("temperature_2m"),
            "feels": cur.get("apparent_temperature"),
            "humidity": cur.get("relative_humidity_2m"),
            "rain_now": cur.get("precipitation"),
            "wind": cur.get("wind_speed_10m"),
            "visibility": cur.get("visibility"),
            "code": code,
            "text": WMO.get(code, "Unknown"),
            "max": first("temperature_2m_max"),
            "min": first("temperature_2m_min"),
            "rain_today": first("precipitation_sum"),
            "rain_chance": first("precipitation_probability_max"),
            "time": cur.get("time"),
            "place": st.capital,
            "flags": [],
        }
        if (w["rain_today"] or 0) >= HEAVY_RAIN_MM:
            w["flags"].append("heavy rain expected")
        if (w["max"] or 0) >= EXTREME_HEAT_C:
            w["flags"].append("extreme heat")
        if code in (95, 96, 99, 82):
            w["flags"].append(WMO[code].lower())
        vis = w["visibility"]
        if vis is not None and vis < POOR_VISIBILITY_M:
            w["flags"].append("poor visibility (haze or fog)")
        out[st.code] = w
    return out


def firms_url(map_key: str, source: str = "VIIRS_NOAA20_NRT", days: int = 1) -> str:
    w, s, e, n = NIGERIA_BBOX
    return f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{map_key}/{source}/{w},{s},{e},{n}/{days}"


def parse_firms(body: bytes, locator: StateLocator) -> list[list]:
    text = body.decode("utf-8", "replace")
    if not text.startswith("latitude"):
        raise ValueError(text[:160] or "empty response")
    fires = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            lat, lon = float(row["latitude"]), float(row["longitude"])
        except (KeyError, ValueError):
            continue
        conf = (row.get("confidence") or "").lower()
        if conf in ("l", "low"):
            continue  # low confidence VIIRS detections are mostly noise
        state = locator.locate(lat, lon)
        if not state:
            continue  # outside Nigeria (the box includes neighbours)
        hhmm = (row.get("acq_time") or "0000").zfill(4)
        when = f"{row.get('acq_date', '')}T{hhmm[:2]}:{hhmm[2:]}:00Z"
        try:
            frp = round(float(row.get("frp") or 0), 1)
        except ValueError:
            frp = 0.0
        fires.append([round(lat, 4), round(lon, 4), state, when, frp, row.get("daynight", "")])
    return fires


def gdacs_url(now: datetime | None = None, days: int = 30) -> str:
    now = now or datetime.now(timezone.utc)
    params = {
        "eventlist": "FL;DR;EQ;TC;VO;WF",
        "fromdate": (now - timedelta(days=days)).strftime("%Y-%m-%d"),
        "todate": now.strftime("%Y-%m-%d"),
        "alertlevel": "green;orange;red",
        "country": "Nigeria",
    }
    return "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?" + urllib.parse.urlencode(params)


def parse_gdacs(body: bytes, locator: StateLocator) -> list[dict]:
    text = body.decode("utf-8", "replace").strip()
    if not text:
        return []  # GDACS returns an empty body when nothing matches
    data = json.loads(text)
    out = []
    for feat in data.get("features", []) or []:
        p = feat.get("properties") or {}
        countries = {c.get("iso3") for c in (p.get("affectedcountries") or []) if isinstance(c, dict)}
        if p.get("iso3") != "NGA" and "NGA" not in countries:
            continue
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        lat = lon = None
        if len(coords) >= 2 and isinstance(coords[0], (int, float)):
            lon, lat = coords[0], coords[1]
        url = p.get("url") or {}
        out.append({
            "id": f"gdacs-{p.get('eventtype')}-{p.get('eventid')}",
            "type": p.get("eventtype"),
            "name": p.get("name") or p.get("eventname") or "Disaster alert",
            "level": (p.get("alertlevel") or "").lower(),
            "from": p.get("fromdate"),
            "to": p.get("todate"),
            "description": (p.get("description") or "")[:300],
            "lat": lat,
            "lon": lon,
            "state": locator.locate(lat, lon) if lat is not None else None,
            "url": url.get("report") if isinstance(url, dict) else None,
        })
    return out


def radar_outages_url(days: int = 7) -> str:
    return f"https://api.cloudflare.com/client/v4/radar/annotations/outages?location=NG&dateRange={days}d&format=json&limit=50"


def parse_radar_outages(body: bytes, gaz) -> list[dict]:
    data = json.loads(body)
    if not data.get("success", False):
        raise ValueError(str(data.get("errors"))[:160])
    out = []
    for a in (data.get("result") or {}).get("annotations", []) or []:
        outage = a.get("outage") or {}
        text = " ".join(str(x) for x in (a.get("description"), a.get("scope")) if x)
        asns = a.get("asnsDetails") or []
        out.append({
            "id": f"radar-{a.get('id')}",
            "start": a.get("startDate"),
            "end": a.get("endDate"),
            "ongoing": not a.get("endDate"),
            "cause": outage.get("outageCause"),
            "type": outage.get("outageType"),
            "scope": a.get("scope"),
            "description": (a.get("description") or "")[:300],
            "networks": [d.get("name") for d in asns if isinstance(d, dict) and d.get("name")][:5],
            "states": gaz.tag(text),
            "url": a.get("linkedUrl"),
        })
    return out


OVERPASS_QUERY = """[out:json][timeout:240];
area["ISO3166-1"="NG"][admin_level=2]->.ng;
(
  nwr["amenity"~"^(police|hospital|fire_station)$"](area.ng);
);
out center tags;"""

KIND = {"police": "police", "hospital": "hospital", "fire_station": "fire"}


def parse_overpass(body: bytes, locator: StateLocator) -> dict[str, list]:
    data = json.loads(body)
    per_state: dict[str, list] = {}
    for el in data.get("elements", []) or []:
        tags = el.get("tags") or {}
        kind = KIND.get(tags.get("amenity"))
        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if not kind or lat is None or lon is None or not in_bbox(lat, lon):
            continue
        state = locator.locate(lat, lon)
        if not state:
            continue
        phone = tags.get("phone") or tags.get("contact:phone") or tags.get("emergency:phone") or ""
        phone = phone.split(";")[0].strip()[:24]
        name = (tags.get("name") or tags.get("name:en") or "").strip()[:80]
        addr = ", ".join(x for x in (tags.get("addr:street"), tags.get("addr:city")) if x)[:80]
        per_state.setdefault(state, []).append([kind, name, round(lat, 5), round(lon, 5), phone, addr, f"{el.get('type', 'n')[0]}{el.get('id')}"])
    for rows in per_state.values():
        rows.sort(key=lambda r: (r[0], r[1] == "", r[1]))
    return per_state


AREAS_QUERY = """[out:json][timeout:240];
area["ISO3166-1"="NG"][admin_level=2]->.ng;
(
  node["place"~"^(city|town|suburb|quarter|neighbourhood)$"]["name"](area.ng);
  relation["boundary"="administrative"]["admin_level"="6"]["name"](area.ng);
);
out center tags;"""

# Lower is more important; used to keep one entry per name and state.
AREA_RANK = {"city": 0, "lga": 1, "town": 2, "suburb": 3, "quarter": 4, "neighbourhood": 5, "village": 6}

VILLAGES_QUERY = """[out:json][timeout:300];
area["ISO3166-1"="NG"][admin_level=2]->.ng;
node["place"~"^(village|hamlet)$"]["name"](area.ng);
out body qt;"""


def parse_overpass_areas(body: bytes, locator: StateLocator) -> list[dict]:
    """Named places people say they live in: cities, towns, suburbs and LGAs."""
    data = json.loads(body)
    best: dict[tuple[str, str], dict] = {}
    for el in data.get("elements", []) or []:
        tags = el.get("tags") or {}
        name = (tags.get("name:en") or tags.get("name") or "").strip()
        if not name or len(name) > 60:
            continue
        kind = "lga" if el.get("type") == "relation" else tags.get("place")
        if kind == "hamlet":
            kind = "village"
        if kind not in AREA_RANK:
            continue
        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if lat is None or lon is None or not in_bbox(lat, lon):
            continue
        state = locator.locate(lat, lon)
        if not state:
            continue
        if kind == "lga":
            name = name.removesuffix(" Local Government Area").removesuffix(" LGA").strip()
        key = (name.lower(), state)
        row = {"n": name, "s": state, "lat": round(lat, 4), "lon": round(lon, 4), "k": kind}
        if key not in best or AREA_RANK[kind] < AREA_RANK[best[key]["k"]]:
            best[key] = row
    return sorted(best.values(), key=lambda r: (r["s"], AREA_RANK[r["k"]], r["n"]))
