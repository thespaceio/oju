import * as maplibregl from '../vendor/maplibre-gl.mjs';

maplibregl.setWorkerUrl(new URL('../vendor/maplibre-gl-worker.mjs', import.meta.url).href);

const NIGERIA_BOUNDS = [[2.6, 4.2], [14.7, 13.95]];
const LEVEL_COLOR = ['match', ['get', 'level'], 'alert', '#ef4b4b', 'watch', '#f0a531', '#2b6f55'];
const NAME = ['coalesce', ['get', 'name:en'], ['get', 'name_en'], ['get', 'name']];

// A quiet dark basemap drawn from OpenFreeMap's free vector tiles. If the
// tiles can't load (offline, blocked), Oju's own layers still draw on the
// plain background.
function baseStyle() {
  return {
    version: 8,
    glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: {
      omt: { type: 'vector', url: 'https://tiles.openfreemap.org/planet', attribution: '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> · <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">© OpenMapTiles</a> · <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap contributors</a>' },
    },
    layers: [
      { id: 'bg', type: 'background', paint: { 'background-color': '#0b1117' } },
      { id: 'landcover', type: 'fill', source: 'omt', 'source-layer': 'landcover', paint: { 'fill-color': '#0e161d', 'fill-opacity': 0.7 } },
      { id: 'urban', type: 'fill', source: 'omt', 'source-layer': 'landuse', filter: ['in', ['get', 'class'], ['literal', ['residential', 'commercial', 'industrial']]], paint: { 'fill-color': '#141d26' } },
      { id: 'water', type: 'fill', source: 'omt', 'source-layer': 'water', paint: { 'fill-color': '#0a2233' } },
      { id: 'waterway', type: 'line', source: 'omt', 'source-layer': 'waterway', minzoom: 6, paint: { 'line-color': '#0d2a3d', 'line-width': ['interpolate', ['linear'], ['zoom'], 6, 0.6, 12, 2] } },
      { id: 'roads-minor', type: 'line', source: 'omt', 'source-layer': 'transportation', minzoom: 11, filter: ['in', ['get', 'class'], ['literal', ['minor', 'service', 'tertiary']]], paint: { 'line-color': '#1b2631', 'line-width': ['interpolate', ['linear'], ['zoom'], 11, 0.5, 16, 4] } },
      { id: 'roads-major', type: 'line', source: 'omt', 'source-layer': 'transportation', minzoom: 5, filter: ['in', ['get', 'class'], ['literal', ['motorway', 'trunk', 'primary', 'secondary']]], paint: { 'line-color': ['match', ['get', 'class'], ['motorway', 'trunk'], '#33414e', '#26323d'], 'line-width': ['interpolate', ['linear'], ['zoom'], 5, 0.4, 10, 1.6, 16, 7] } },
      { id: 'country-line', type: 'line', source: 'omt', 'source-layer': 'boundary', filter: ['all', ['==', ['get', 'admin_level'], 2], ['!=', ['get', 'maritime'], 1]], paint: { 'line-color': '#4b5b6b', 'line-width': 1.2 } },
      { id: 'region-line', type: 'line', source: 'omt', 'source-layer': 'boundary', filter: ['==', ['get', 'admin_level'], 4], paint: { 'line-color': '#26323e', 'line-width': 0.7, 'line-dasharray': [2, 2] } },
      { id: 'place-label', type: 'symbol', source: 'omt', 'source-layer': 'place', minzoom: 7, filter: ['in', ['get', 'class'], ['literal', ['city', 'town', 'suburb', 'village']]], layout: { 'text-field': NAME, 'text-font': ['Noto Sans Regular'], 'text-size': ['interpolate', ['linear'], ['zoom'], 7, 10, 13, 13] }, paint: { 'text-color': '#7f8e9c', 'text-halo-color': '#0b1117', 'text-halo-width': 1.2 } },
    ],
  };
}

function plainStyle() {
  return {
    version: 8,
    glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: {},
    layers: [
      { id: 'bg', type: 'background', paint: { 'background-color': '#0b1117' } },
      { id: 'place-label', type: 'background', paint: { 'background-opacity': 0 } },
    ],
  };
}

export class OjuMap {
  constructor(container, { onStateClick, onPlaceClick } = {}) {
    this.onStateClick = onStateClick;
    this.onPlaceClick = onPlaceClick;
    this.map = new maplibregl.Map({
      container,
      style: baseStyle(),
      bounds: NIGERIA_BOUNDS,
      fitBoundsOptions: { padding: { top: 110, bottom: window.innerWidth >= 900 ? 30 : 190, left: window.innerWidth >= 900 ? 440 : 20, right: 20 } },
      maxBounds: [[-2, 1], [19.5, 17]],
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
    });
    this.map.touchZoomRotate.disableRotation();
    // If the basemap can't load (offline, blocked, provider down) MapLibre
    // never fires 'load', so after a short wait Oju swaps in a plain style and
    // keeps going. The app's own layers never depend on the basemap.
    this.ready = new Promise((res) => {
      let done = false;
      const finish = () => { if (!done) { done = true; res(); } };
      const fallback = () => {
        if (done) return;
        this.basemap = false;
        this.map.setStyle(plainStyle(), { diff: false });
        this.map.once('style.load', finish);
      };
      this.map.once('load', finish);
      this.map.on('error', (e) => { if (!done && e?.sourceId === 'omt') fallback(); });
      setTimeout(fallback, 8000);
    });
    this.basemap = true;
    this.trafficKey = null;
    this.ready.then(() => this._init());
  }

  _init() {
    const m = this.map;
    const empty = { type: 'FeatureCollection', features: [] };
    for (const id of ['states', 'lgas', 'zones', 'bubbles', 'events', 'fires', 'disasters', 'places', 'contacts', 'me']) m.addSource(id, { type: 'geojson', data: empty });

    m.addLayer({ id: 'states-fill', type: 'fill', source: 'states', paint: {
      'fill-color': LEVEL_COLOR,
      'fill-opacity': ['match', ['get', 'level'], 'alert', 0.28, 'watch', 0.2, 0.06],
    } }, 'place-label');
    m.addLayer({ id: 'states-line', type: 'line', source: 'states', paint: {
      'line-color': ['case', ['boolean', ['feature-state', 'selected'], false], '#e8eef4', '#3b4a59'],
      'line-width': ['case', ['boolean', ['feature-state', 'selected'], false], 2.2, 0.8],
    } }, 'place-label');

    m.addLayer({ id: 'lgas-line', type: 'line', source: 'lgas', minzoom: 7, paint: {
      'line-color': '#2b3846', 'line-width': ['interpolate', ['linear'], ['zoom'], 7, 0.4, 11, 1.2],
    } }, 'states-line');
    m.addLayer({ id: 'lga-label', type: 'symbol', source: 'lgas', minzoom: 9, layout: {
      'text-field': ['get', 'name'], 'text-font': ['Noto Sans Regular'], 'text-size': 11, 'symbol-placement': 'point',
    }, paint: { 'text-color': '#5f6e7c', 'text-halo-color': '#0b1117', 'text-halo-width': 1 } }, 'place-label');
    m.addLayer({ id: 'zones-fill', type: 'fill', source: 'zones', paint: {
      'fill-color': ['match', ['get', 'sev'], 3, '#ef4b4b', '#f0a531'], 'fill-opacity': ['*', 0.22, ['get', 'strength']],
    } });
    m.addLayer({ id: 'zones-line', type: 'line', source: 'zones', paint: {
      'line-color': ['match', ['get', 'sev'], 3, '#ef4b4b', '#f0a531'], 'line-opacity': ['get', 'strength'], 'line-width': 1.2, 'line-dasharray': [2, 1.5],
    } });
    m.addLayer({ id: 'fires', type: 'circle', source: 'fires', layout: { visibility: 'none' }, paint: {
      'circle-color': '#ff8a3d', 'circle-opacity': 0.85,
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 5, 1.6, 10, 4],
      'circle-stroke-color': '#3a1500', 'circle-stroke-width': 0.5,
    } });
    m.addLayer({ id: 'disasters', type: 'circle', source: 'disasters', paint: {
      'circle-color': ['match', ['get', 'level'], 'red', '#ef4b4b', 'orange', '#f0a531', '#4d9fff'],
      'circle-radius': 11, 'circle-opacity': 0.25, 'circle-stroke-width': 2,
      'circle-stroke-color': ['match', ['get', 'level'], 'red', '#ef4b4b', 'orange', '#f0a531', '#4d9fff'],
    } });
    m.addLayer({ id: 'places', type: 'circle', source: 'places', minzoom: 9, paint: {
      'circle-color': ['match', ['get', 'kind'], 'police', '#4d9fff', 'hospital', '#1fb978', '#ef4b4b'],
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 9, 3.5, 15, 7],
      'circle-stroke-color': '#0b1117', 'circle-stroke-width': 1.5,
    } });
    m.addLayer({ id: 'events', type: 'circle', source: 'events', paint: {
      'circle-color': ['match', ['get', 'sev'], 3, '#ef4b4b', 2, '#f0a531', '#8c9aa8'],
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 5, ['+', 4, ['min', 4, ['get', 'n']]], 10, ['+', 7, ['min', 5, ['get', 'n']]]],
      'circle-opacity': 0.9, 'circle-stroke-color': '#0b1117', 'circle-stroke-width': 1.5,
    } });
    m.addLayer({ id: 'contacts', type: 'circle', source: 'contacts', paint: {
      'circle-color': '#a78bfa', 'circle-radius': 6, 'circle-stroke-color': '#1d1430', 'circle-stroke-width': 2,
    } });
    m.addLayer({ id: 'bubbles', type: 'circle', source: 'bubbles', filter: ['>', ['get', 'n'], 0], paint: {
      'circle-color': LEVEL_COLOR,
      'circle-opacity': 0.92,
      'circle-radius': ['interpolate', ['linear'], ['get', 'n'], 1, 9, 5, 13, 20, 20],
      'circle-stroke-color': '#0b1117', 'circle-stroke-width': 2,
    } });
    m.addLayer({ id: 'bubble-count', type: 'symbol', source: 'bubbles', filter: ['>', ['get', 'n'], 0], layout: {
      'text-field': ['to-string', ['get', 'n']], 'text-font': ['Noto Sans Bold'], 'text-size': 11, 'text-allow-overlap': true,
    }, paint: { 'text-color': '#0b1117' } });
    m.addLayer({ id: 'state-label', type: 'symbol', source: 'bubbles', maxzoom: 9, layout: {
      'text-field': ['get', 'label'], 'text-font': ['Noto Sans Regular'], 'text-size': ['interpolate', ['linear'], ['zoom'], 5, 9.5, 8, 12.5],
      'text-offset': [0, 1.5], 'text-anchor': 'top', 'text-optional': true,
    }, paint: { 'text-color': '#b8c4cf', 'text-halo-color': '#0b1117', 'text-halo-width': 1.4 } });
    m.addLayer({ id: 'me-halo', type: 'circle', source: 'me', paint: { 'circle-color': '#4d9fff', 'circle-opacity': 0.18, 'circle-radius': 18 } });
    m.addLayer({ id: 'me', type: 'circle', source: 'me', paint: { 'circle-color': '#4d9fff', 'circle-radius': 7, 'circle-stroke-color': '#fff', 'circle-stroke-width': 2.5 } });

    // LGA outlines are half a megabyte, so they load the first time someone zooms in.
    const loadLgas = async () => {
      if (this.lgasLoaded || m.getZoom() < 6.5) return;
      this.lgasLoaded = true;
      try {
        const res = await fetch('data/lgas.geojson');
        if (res.ok) m.getSource('lgas').setData(await res.json());
      } catch { this.lgasLoaded = false; }
    };
    m.on('zoomend', loadLgas);
    loadLgas();

    const pick = (e) => {
      const f = e.features?.[0];
      if (f && this.onStateClick) this.onStateClick(f.properties.code);
    };
    for (const id of ['states-fill', 'bubbles']) {
      m.on('click', id, pick);
      m.on('mouseenter', id, () => { m.getCanvas().style.cursor = 'pointer'; });
      m.on('mouseleave', id, () => { m.getCanvas().style.cursor = ''; });
    }
    for (const id of ['events', 'places', 'contacts', 'disasters', 'fires']) {
      m.on('click', id, (e) => {
        const f = e.features?.[0];
        if (!f) return;
        e.preventDefault?.();
        this.onPlaceClick?.(id, f.properties, f.geometry.coordinates);
      });
    }
  }

  async setStates(states, live, boundaries) {
    await this.ready;
    const levels = live?.states || {};
    const enrich = (code) => ({ code, level: levels[code]?.level || 'calm', score: levels[code]?.score || 0 });
    if (boundaries?.features?.length) {
      this.map.getSource('states').setData({
        type: 'FeatureCollection',
        features: boundaries.features.map((f, i) => ({ ...f, id: i + 1, properties: { ...f.properties, ...enrich(f.properties.code) } })),
      });
      this.featureIds = new Map(boundaries.features.map((f, i) => [f.properties.code, i + 1]));
    }
    this.map.getSource('bubbles').setData({
      type: 'FeatureCollection',
      features: states.map((s) => {
        const box = levels[s.code] || {};
        const n = Object.values(box.counts || {}).reduce((a, b) => a + b, 0);
        return { type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
          properties: { ...enrich(s.code), n, label: s.code === 'FC' ? 'FCT' : s.name } };
      }),
    });
  }

  select(code) {
    if (!this.featureIds) return;
    if (this.selected) this.map.setFeatureState({ source: 'states', id: this.selected }, { selected: false });
    this.selected = this.featureIds.get(code);
    if (this.selected) this.map.setFeatureState({ source: 'states', id: this.selected }, { selected: true });
  }

  async setPoints(source, features) {
    await this.ready;
    this.map.getSource(source).setData({ type: 'FeatureCollection', features });
  }

  async setVisible(layerIds, visible) {
    await this.ready;
    for (const id of [].concat(layerIds)) if (this.map.getLayer(id)) this.map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
  }

  async setTraffic(key, on) {
    await this.ready;
    const m = this.map;
    for (const id of ['traffic-flow', 'traffic-incidents']) {
      if (m.getLayer(id)) m.removeLayer(id);
      if (m.getSource(id)) m.removeSource(id);
    }
    if (!on || !key) return;
    const k = encodeURIComponent(key);
    m.addSource('traffic-flow', { type: 'raster', tileSize: 256, minzoom: 6, maxzoom: 18,
      tiles: [`https://api.tomtom.com/traffic/map/4/tile/flow/relative0-dark/{z}/{x}/{y}.png?key=${k}&tileSize=256`],
      attribution: 'Traffic © TomTom' });
    m.addLayer({ id: 'traffic-flow', type: 'raster', source: 'traffic-flow', paint: { 'raster-opacity': 0.9 } }, 'states-fill');
    m.addSource('traffic-incidents', { type: 'raster', tileSize: 256, minzoom: 8, maxzoom: 18,
      tiles: [`https://api.tomtom.com/traffic/map/4/tile/incidents/night/{z}/{x}/{y}.png?key=${k}&tileSize=256`] });
    m.addLayer({ id: 'traffic-incidents', type: 'raster', source: 'traffic-incidents' }, 'fires');
  }

  flyToState(state, boundaries) {
    const f = boundaries?.features?.find((x) => x.properties.code === state.code);
    const pad = window.innerWidth >= 900 ? { top: 90, bottom: 40, left: 450, right: 40 } : { top: 110, bottom: Math.round(window.innerHeight * 0.55), left: 30, right: 30 };
    if (f) {
      let w = 180, s = 90, e = -180, n = -90;
      const walk = (c) => { if (typeof c[0] === 'number') { w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1]); } else c.forEach(walk); };
      walk(f.geometry.coordinates);
      this.map.fitBounds([[w, s], [e, n]], { padding: pad, duration: 700 });
    } else {
      this.map.flyTo({ center: [state.lon, state.lat], zoom: 7.2, padding: pad, duration: 700 });
    }
  }

  flyTo(lat, lon, zoom = 12) {
    const pad = window.innerWidth >= 900 ? { left: 440, top: 60, right: 20, bottom: 20 } : { top: 100, bottom: Math.round(window.innerHeight * 0.5), left: 20, right: 20 };
    this.map.flyTo({ center: [lon, lat], zoom, padding: pad, duration: 800 });
  }

  popup(lngLat, nodes) {
    this._popup?.remove();
    const div = document.createElement('div');
    div.append(...nodes);
    this._popup = new maplibregl.Popup({ closeButton: true, maxWidth: '280px' }).setLngLat(lngLat).setDOMContent(div).addTo(this.map);
  }

  resetView() {
    this.map.fitBounds(NIGERIA_BOUNDS, { padding: { top: 110, bottom: window.innerWidth >= 900 ? 30 : 190, left: window.innerWidth >= 900 ? 440 : 20, right: 20 }, duration: 600 });
  }
}
