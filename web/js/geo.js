// Geometry helpers shared by the map and the "near me" lists.

export function haversineKm(lat1, lon1, lat2, lon2) {
  const r = Math.PI / 180;
  const dp = (lat2 - lat1) * r;
  const dl = (lon2 - lon1) * r;
  const a = Math.sin(dp / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dl / 2) ** 2;
  return 2 * 6371.0088 * Math.asin(Math.min(1, Math.sqrt(a)));
}

function ringContains(ring, x, y) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function polygonContains(poly, x, y) {
  if (!poly.length || !ringContains(poly[0], x, y)) return false;
  return !poly.slice(1).some((hole) => ringContains(hole, x, y));
}

export function geometryContains(geom, lon, lat) {
  if (!geom) return false;
  if (geom.type === 'Polygon') return polygonContains(geom.coordinates, lon, lat);
  if (geom.type === 'MultiPolygon') return geom.coordinates.some((p) => polygonContains(p, lon, lat));
  return false;
}

// Which state is this point in? Uses boundaries when we have them, else the
// nearest capital (and says so through `exact`).
export function locateState(lat, lon, states, boundaries) {
  if (boundaries?.features?.length) {
    for (const f of boundaries.features) {
      if (geometryContains(f.geometry, lon, lat)) return { code: f.properties.code, exact: true };
    }
    return { code: null, exact: true };
  }
  let best = null;
  let bestD = Infinity;
  for (const s of states) {
    const d = haversineKm(lat, lon, s.lat, s.lon);
    if (d < bestD) { bestD = d; best = s.code; }
  }
  return { code: bestD < 300 ? best : null, exact: false };
}

export function nearestStates(lat, lon, states, withinKm = 220) {
  return states
    .map((s) => ({ code: s.code, d: haversineKm(lat, lon, s.lat, s.lon) }))
    .filter((s) => s.d <= withinKm)
    .sort((a, b) => a.d - b.d)
    .map((s) => s.code);
}
