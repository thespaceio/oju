"""Downloads Nigeria's state boundaries from geoBoundaries and writes a small GeoJSON.

geoBoundaries (gbOpen, CC BY 4.0) publishes simplified ADM1 shapes. This script
simplifies them further for phones, tags each state with Oju's two-letter code
and writes web/data/states.geojson. Run it in CI, where the network is open.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from oju.geo import StateLocator, geometry_bbox, simplify_geometry  # noqa: E402
from oju.http import fetch  # noqa: E402

API = "https://www.geoboundaries.org/api/current/gbOpen/NGA/ADM1/"
API_LGA = "https://www.geoboundaries.org/api/current/gbOpen/NGA/ADM2/"
ALIASES = {"nassarawa": "nasarawa", "fct": "federal capital territory", "abuja": "federal capital territory",
           "federal capital territory abuja": "federal capital territory",
           "abuja federal capital territory": "federal capital territory", "akwa-ibom": "akwa ibom",
           "cross-river": "cross river"}


def norm(name: str) -> str:
    n = name.lower().replace(" state", "").strip()
    return ALIASES.get(n, n)


def main() -> int:
    states = json.loads((ROOT / "pipeline" / "data" / "states.json").read_text())
    by_name = {norm(s["name"]): s for s in states}
    meta = json.loads(fetch(API, timeout=60))
    url = meta.get("simplifiedGeometryGeoJSON") or meta["gjDownloadURL"]
    raw = json.loads(fetch(url, timeout=120))
    features, missing = [], []
    for f in raw["features"]:
        name = f["properties"].get("shapeName", "")
        st = by_name.get(norm(name))
        if not st:
            missing.append(name)
            continue
        geom = simplify_geometry(f["geometry"], tolerance=0.004)
        features.append({"type": "Feature", "properties": {"code": st["code"], "name": st["name"]}, "geometry": geom})
    found = {f["properties"]["code"] for f in features}
    absent = [s["name"] for s in states if s["code"] not in found]
    if missing or absent:
        print("unmatched shapes:", missing, "states without a shape:", absent)
        return 1
    out = {"type": "FeatureCollection",
           "attribution": "State boundaries: geoBoundaries gbOpen (CC BY 4.0), " + meta.get("boundarySource", ""),
           "features": sorted(features, key=lambda f: f["properties"]["code"])}
    path = ROOT / "web" / "data" / "states.geojson"
    path.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {path} ({path.stat().st_size // 1024} KB, {len(features)} states)")
    return write_lgas(states, out)


def write_lgas(states: list, state_shapes: dict) -> int:
    """LGA outlines, each tagged with the state its middle falls in."""
    meta = json.loads(fetch(API_LGA, timeout=60))
    raw = json.loads(fetch(meta.get("simplifiedGeometryGeoJSON") or meta["gjDownloadURL"], timeout=180))
    locator = StateLocator(states, state_shapes)
    features, unplaced = [], []
    for f in raw["features"]:
        name = f["properties"].get("shapeName", "").strip()
        w, s, e, n = geometry_bbox(f["geometry"])
        code = locator.locate((s + n) / 2, (w + e) / 2)
        if not code:
            # A crescent-shaped LGA can have its box middle outside itself; try its first vertex.
            ring = f["geometry"]["coordinates"][0] if f["geometry"]["type"] == "Polygon" else f["geometry"]["coordinates"][0][0]
            code = locator.locate(ring[0][1], ring[0][0])
        if not code:
            unplaced.append(name)
            continue
        geom = simplify_geometry(f["geometry"], tolerance=0.006, digits=3)
        features.append({"type": "Feature", "properties": {"name": name, "state": code}, "geometry": geom})
    out = {"type": "FeatureCollection",
           "attribution": "LGA boundaries: geoBoundaries gbOpen (CC BY 4.0), " + meta.get("boundarySource", ""),
           "features": features}
    path = ROOT / "web" / "data" / "lgas.geojson"
    path.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {path} ({path.stat().st_size // 1024} KB, {len(features)} LGAs, {len(unplaced)} unplaced: {unplaced[:10]})")
    return 0 if len(features) > 700 else 1


if __name__ == "__main__":
    sys.exit(main())
