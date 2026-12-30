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

from oju.geo import simplify_geometry  # noqa: E402
from oju.http import fetch  # noqa: E402

API = "https://www.geoboundaries.org/api/current/gbOpen/NGA/ADM1/"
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
