import { h, clear, toast, timeAgo, telHref, whatsappHref, directionsHref, formatKm, svgIcon, ICONS } from './dom.js';
import { haversineKm, locateState, nearestStates } from './geo.js';
import { OjuMap } from './map.js';
import { Vault } from './vault.js';
import { AreaIndex, parseVCards, contactPickerSupported, pickContacts } from './contacts.js';
import { weekly, weeklyChart, changeText, statsRow, chartLegend, coverageNote, stateTable } from './trends.js';

const $ = (id) => document.getElementById(id);
const LEVEL_TEXT = { alert: 'Alert', watch: 'Watch', calm: 'Calm' };
const KIND_TEXT = { police: 'Police', hospital: 'Hospital', fire: 'Fire station' };
const KIND_ABBR = { police: 'P', hospital: 'H', fire: 'F' };
const SETTINGS_KEY = 'oju.settings.v1';

const app = {
  live: null,
  states: [],
  byCode: {},
  boundaries: null,
  hotlines: null,
  areas: null,
  areaIndex: null,
  places: new Map(),
  me: null,
  selected: null,
  catFilter: null,
  showAllStories: false,
  summary: null,
  trendSort: 'n',
  layers: { alerts: true, fires: false, disasters: true, traffic: false, services: true, contacts: true },
  settings: loadSettings(),
  vault: new Vault(),
};

function loadSettings() {
  const base = { tomtomKey: '', dataSaver: false, watched: [], notify: false, seen: [] };
  try { return { ...base, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') }; } catch { return base; }
}
function saveSettings() {
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(app.settings)); } catch { /* private mode */ }
}

async function getJSON(path, { optional = false } = {}) {
  try {
    const res = await fetch(path, { cache: 'no-cache' });
    if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
    return await res.json();
  } catch (e) {
    if (optional) return null;
    throw e;
  }
}

// ---------------------------------------------------------------- sheet & tabs

function setSheet(size) {
  const sheet = $('sheet');
  sheet.classList.remove('half', 'full');
  if (size !== 'peek') sheet.classList.add(size);
  sheet.dataset.size = size;
  document.body.dataset.sheet = size;
}

function showTab(name, { open = true } = {}) {
  for (const t of document.querySelectorAll('.tab')) t.setAttribute('aria-selected', String(t.dataset.tab === name));
  for (const p of document.querySelectorAll('.panel')) p.hidden = p.id !== `panel-${name}`;
  app.tab = name;
  if (open && ($('sheet').dataset.size || 'peek') === 'peek') setSheet('half');
  if (name === 'near') renderNear();
  if (name === 'trends') renderTrends();
  if (name === 'private') renderPrivate();
}

// ---------------------------------------------------------------- shared bits

function levelPill(level) {
  return h('span', { class: `pill ${level}` }, LEVEL_TEXT[level] || level);
}

function storyCard(s) {
  const img = !app.settings.dataSaver && s.image;
  const meta = h('div', { class: 'meta' },
    h('span', { class: `sev sev-${s.sev}`, title: `Severity ${s.sev} of 3` }),
    h('span', {}, s.source),
    h('span', {}, '·'),
    h('span', {}, timeAgo(s.published)),
    s.states.map((c) => h('span', { class: 'tag' }, app.byCode[c]?.name === 'Federal Capital Territory' ? 'FCT' : (app.byCode[c]?.name || c))),
  );
  const a = h('a', { class: `story${img ? '' : ' noimg'}`, href: s.url, target: '_blank', rel: 'noopener noreferrer' },
    h('div', {}, h('div', { class: 't' }, s.title), meta));
  if (img) {
    const im = h('img', { class: 'thumb', src: s.image, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer', decoding: 'async' });
    im.addEventListener('error', () => { im.remove(); a.classList.add('noimg'); });
    a.append(im);
  }
  return h('div', { class: 'card' }, a);
}

const CAS_WORD = { killed: 'killed', abducted: 'abducted', injured: 'injured', missing: 'missing' };

function casualtyText(cas = {}) {
  return Object.keys(CAS_WORD).filter((k) => cas[k]).map((k) => `${cas[k]} ${CAS_WORD[k]}`).join(', ');
}

// Events group stories about one incident. Older data files have no events,
// so each incident story becomes its own event.
function liveEvents() {
  const live = app.live;
  if (!live) return [];
  if (Array.isArray(live.events)) return live.events;
  return live.stories.filter((s) => s.sev > 0 && (s.local ?? true)).map((s) => ({
    id: s.id, story_ids: [s.id], title: s.title, url: s.url, image: s.image, cats: s.cats, sev: s.sev, states: s.states,
    place: null, casualties: {}, first_seen: s.published, last_seen: s.published,
    outlets: [{ source: s.source, url: s.url, title: s.title, published: s.published }], n_outlets: 1,
  }));
}

function eventCard(ev) {
  const img = !app.settings.dataSaver && ev.image;
  const cas = casualtyText(ev.casualties);
  const where = [ev.place?.name, ...ev.states.map((c) => (c === 'FC' ? 'FCT' : app.byCode[c]?.name || c))].filter(Boolean);
  const meta = h('div', { class: 'meta' },
    h('span', { class: `sev sev-${ev.sev}`, title: `Severity ${ev.sev} of 3` }),
    h('span', {}, timeAgo(ev.last_seen)),
    where.length ? h('span', { class: 'tag' }, [...new Set(where)].join(', ')) : null,
    h('span', { class: `tag${ev.n_outlets > 1 ? ' confirmed' : ''}`, title: 'Number of newsrooms reporting this' },
      ev.n_outlets > 1 ? `${ev.n_outlets} outlets` : ev.outlets[0]?.source || '1 outlet'));
  const head = h('a', { class: `story${img ? '' : ' noimg'}`, href: ev.url, target: '_blank', rel: 'noopener noreferrer' },
    h('div', {}, cas ? h('div', { class: 'toll' }, cas) : null, h('div', { class: 't' }, ev.title), meta));
  if (img) {
    const im = h('img', { class: 'thumb', src: ev.image, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer', decoding: 'async' });
    im.addEventListener('error', () => { im.remove(); head.classList.add('noimg'); });
    head.append(im);
  }
  const card = h('div', { class: 'card' }, head);
  if (ev.n_outlets > 1) {
    card.append(h('details', { class: 'outlets' }, h('summary', { class: 'tiny muted' }, 'Read it in each outlet'),
      h('div', { class: 'stack section' }, ev.outlets.map((o) => h('a', { class: 'small', href: o.url, target: '_blank', rel: 'noopener noreferrer' },
        `${o.source} · ${timeAgo(o.published)}: ${o.title}`)))));
  }
  return card;
}

function callButton(number, label = 'Call') {
  return h('a', { class: 'btn callbtn', href: telHref(number), 'aria-label': `${label} ${number}` }, svgIcon(ICONS.phone), label);
}

function sourcesLine() {
  const src = app.live?.sources || [];
  const ok = src.filter((s) => s.status === 'ok').length;
  return h('button', { class: 'btn block', type: 'button', onclick: openSources },
    `${ok} of ${src.length} sources live · see which`);
}

function stateName(code) {
  const s = app.byCode[code];
  return s ? (s.code === 'FC' ? 'FCT Abuja' : s.name) : code;
}

// ---------------------------------------------------------------- Now tab

function renderNow() {
  const panel = clear($('panel-now'));
  const live = app.live;
  if (!live) { panel.append(h('div', { class: 'empty' }, 'Loading live data…')); return; }
  const boxes = live.states;
  const count = (lvl) => Object.values(boxes).filter((b) => b.level === lvl).length;

  panel.append(
    h('div', { class: 'summary-grid' },
      h('div', { class: 'stat alert' }, h('b', {}, count('alert')), h('span', {}, 'states on alert')),
      h('div', { class: 'stat watch' }, h('b', {}, count('watch')), h('span', {}, 'to watch')),
      h('div', { class: 'stat calm' }, h('b', {}, count('calm')), h('span', {}, 'calm'))),
    h('div', { class: 'section legend' },
      h('span', {}, h('i', { class: 'l-alert' }), 'Alert: deaths, abductions or a major warning'),
      h('span', {}, h('i', { class: 'l-watch' }), 'Watch: incidents or weather warnings'),
      h('span', {}, h('i', { class: 'l-calm' }), 'Calm: nothing reported')),
  );

  const hot = Object.entries(boxes).filter(([, b]) => b.level !== 'calm')
    .sort((a, b) => (b[1].level === 'alert') - (a[1].level === 'alert') || b[1].score - a[1].score).slice(0, 10);
  const sec = h('div', { class: 'section' }, h('h3', {}, 'States to watch'));
  if (!hot.length) sec.append(h('div', { class: 'empty' }, 'Nothing flagged right now.'));
  const list = h('div', { class: 'stack' });
  for (const [code, b] of hot) {
    list.append(h('button', { class: 'card click state-row', type: 'button', onclick: () => selectState(code) },
      h('span', { class: `bar ${b.level}` }),
      h('div', {}, h('div', { class: 'name' }, stateName(code)), h('div', { class: 'why' }, b.reasons[0] || '')),
      levelPill(b.level)));
  }
  sec.append(list);
  panel.append(sec);

  const all = liveEvents();
  const incidents = all.filter((e) => !app.catFilter || e.cats.includes(app.catFilter));
  const cats = h('div', { class: 'row-wrap' },
    h('button', { class: 'chip small', type: 'button', 'aria-pressed': String(!app.catFilter), onclick: () => { app.catFilter = null; renderNow(); } }, 'All'),
    Object.entries(live.categories).map(([k, v]) => {
      const n = all.filter((e) => e.cats.includes(k)).length;
      return n ? h('button', { class: 'chip small', type: 'button', 'aria-pressed': String(app.catFilter === k), onclick: () => { app.catFilter = app.catFilter === k ? null : k; renderNow(); } }, `${v} ${n}`) : null;
    }));
  const feed = h('div', { class: 'stack' });
  const shown = app.showAllStories ? incidents : incidents.slice(0, 25);
  shown.forEach((e) => feed.append(eventCard(e)));
  if (!incidents.length) feed.append(h('div', { class: 'empty' }, 'No incidents reported in the last 48 hours.'));
  if (incidents.length > shown.length) feed.append(h('button', { class: 'btn block', type: 'button', onclick: () => { app.showAllStories = true; renderNow(); } }, `Show ${incidents.length - shown.length} more`));
  const nStories = all.reduce((a, e) => a + (e.story_ids?.length || 1), 0);
  panel.append(h('div', { class: 'section' }, h('h3', {}, 'Latest incidents'),
    h('p', { class: 'tiny faint' }, `${all.length} incidents from ${nStories} news reports. Stories about the same incident are grouped.`),
    cats, h('div', { class: 'section' }, feed)));

  panel.append(h('div', { class: 'section' },
    h('p', { class: 'tiny faint' }, 'Reports come from Nigerian newsrooms and the GDELT news index and are sorted by keyword rules. Tolls are the highest number any outlet reported. They can be late or wrong, so tap through to read the source.'),
    sourcesLine()));
}

// ---------------------------------------------------------------- State tab

function hotlineBlock(code) {
  const hl = app.hotlines;
  const wrap = h('div', { class: 'stack' });
  wrap.append(h('div', { class: 'card call' },
    h('div', {}, h('div', { class: 'label' }, 'Emergency 112'), h('div', { class: 'tiny muted' }, 'Police, ambulance, fire. Free from any network.')),
    callButton('112')));
  for (const e of hl?.states?.[code] || []) {
    wrap.append(h('div', { class: 'card call' }, h('div', {}, h('div', { class: 'label' }, `${e.label} ${e.number}`), e.note ? h('div', { class: 'tiny muted' }, e.note) : null), callButton(e.number)));
  }
  const lines = hl?.police_lines?.[code] || [];
  if (lines.length) {
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'h-row' }, h('div', { class: 'label' }, 'State police control room'), h('span', { class: 'tag' }, 'unverified')),
      h('div', { class: 'stack section' }, lines.map((n) => h('div', { class: 'call' }, h('span', {}, n), callButton(n)))),
      h('p', { class: 'tiny faint' }, 'From a list published by ', h('a', { href: hl.police_lines._source_url, target: '_blank', rel: 'noopener noreferrer' }, 'Pulse Nigeria'), ' that names no official source. Try 112 first.')));
  }
  const national = (hl?.national || []).filter((e) => e.number !== '112');
  wrap.append(h('details', { class: 'card' }, h('summary', {}, 'National lines'),
    h('div', { class: 'stack section' }, national.map((e) => h('div', { class: 'call' },
      h('div', {}, h('div', { class: 'label' }, `${e.label}`), h('div', { class: 'tiny muted' }, `${e.number}${e.verified ? '' : ' · unverified'}`)),
      callButton(e.number))))));
  return wrap;
}

function weatherBlock(w) {
  if (!w) return h('div', { class: 'card muted small' }, 'Weather unavailable right now.');
  return h('div', { class: 'card weather' },
    h('div', { class: 'temp' }, `${Math.round(w.temp)}°`),
    h('div', {}, h('b', {}, w.text), h('span', { class: 'muted' }, ` in ${w.place}`)),
    h('div', { class: 'small muted' },
      `Feels ${Math.round(w.feels)}° · today ${Math.round(w.min)}° to ${Math.round(w.max)}° · rain ${w.rain_chance ?? 0}% · wind ${Math.round(w.wind)} km/h`
      + (w.visibility != null ? ` · visibility ${w.visibility >= 10000 ? '10+ km' : formatKm(w.visibility / 1000)}` : '')),
    w.flags?.length ? h('div', { class: 'notice', style: { 'grid-column': '1 / -1' } }, w.flags.join(' · ')) : null);
}

function renderState(code) {
  const panel = clear($('panel-state'));
  if (!code) {
    panel.append(h('div', { class: 'empty' }, 'Tap a state on the map, or pick one below.'), statePicker());
    return;
  }
  const st = app.byCode[code];
  const box = app.live?.states?.[code] || { level: 'calm', reasons: [], counts: {} };
  panel.append(
    h('div', { class: 'h-row' },
      h('div', {}, h('h2', {}, st.code === 'FC' ? 'Federal Capital Territory' : `${st.name} State`), h('div', { class: 'small muted' }, `Capital ${st.capital} · ${st.zone}`)),
      levelPill(box.level)),
    h('div', { class: 'section actions' }, watchButton(code)),
  );
  if (box.reasons?.length) panel.append(h('div', { class: 'section stack' }, box.reasons.map((r) => h('div', { class: 'small' }, `• ${r}`))));
  else panel.append(h('p', { class: 'small muted' }, 'Nothing reported in the last 24 hours.'));

  panel.append(h('div', { class: 'section' }, h('h3', {}, 'Weather now'), weatherBlock(box.weather)));
  panel.append(stateHistoryBlock(code));

  const stories = (app.live?.stories || []).filter((s) => s.states.includes(code));
  const incidents = liveEvents().filter((e) => e.states.includes(code));
  const others = stories.filter((s) => s.sev === 0);
  const feed = h('div', { class: 'stack' }, incidents.slice(0, 20).map(eventCard));
  if (!incidents.length) feed.append(h('div', { class: 'empty' }, 'No incidents reported in the last 48 hours.'));
  panel.append(h('div', { class: 'section' }, h('h3', {}, 'Incidents'), feed));
  if (others.length) panel.append(h('details', { class: 'section' }, h('summary', { class: 'muted' }, `Other news from ${st.name} (${others.length})`), h('div', { class: 'stack section' }, others.slice(0, 20).map(storyCard))));

  const disasters = (app.live?.disasters || []).filter((d) => d.state === code);
  const outages = (app.live?.outages || []).filter((o) => o.states.includes(code));
  if (disasters.length || outages.length || box.fires) {
    const sec = h('div', { class: 'section stack' }, h('h3', {}, 'Warnings and signals'));
    for (const d of disasters) sec.append(h('div', { class: 'card' }, h('div', { class: 'h-row' }, h('b', {}, d.name), h('span', { class: `pill ${d.level === 'green' ? 'calm' : d.level === 'orange' ? 'watch' : 'alert'}` }, `GDACS ${d.level}`)), d.url ? h('a', { class: 'small', href: d.url, target: '_blank', rel: 'noopener noreferrer' }, 'GDACS report') : null));
    for (const o of outages) sec.append(h('div', { class: 'card' }, h('b', {}, `Internet disruption${o.ongoing ? ' (ongoing)' : ''}`), h('div', { class: 'small muted' }, [o.description || o.scope, o.networks.join(', '), o.cause?.replace(/_/g, ' ').toLowerCase()].filter(Boolean).join(' · ')), o.url ? h('a', { class: 'small', href: o.url, target: '_blank', rel: 'noopener noreferrer' }, 'Source') : null));
    if (box.fires) sec.append(h('div', { class: 'card small' }, h('b', {}, `${box.fires} satellite fire detection${box.fires > 1 ? 's' : ''} today`), h('div', { class: 'muted' }, 'NASA FIRMS. In the dry season most are farm and bush burning, not emergencies. Turn on the Fires layer to see them.')));
    panel.append(sec);
  }

  panel.append(h('div', { class: 'section' }, h('h3', {}, 'Emergency numbers'), hotlineBlock(code)));
  const svc = h('div', { class: 'section' }, h('h3', {}, 'Police, hospitals and fire stations'));
  const btn = h('button', { class: 'btn block', type: 'button', onclick: async () => {
    btn.disabled = true;
    const rows = await loadPlaces([code]);
    showPlacesOnMap(rows);
    app.layers.services = true; renderLayerChips();
    btn.textContent = rows.length ? `${rows.length} places shown on the map. Zoom in to see them.` : 'No places mapped in OpenStreetMap for this state yet.';
  } }, 'Show them on the map');
  svc.append(btn);
  panel.append(svc);
}

function statePicker() {
  const sel = h('select', { 'aria-label': 'Choose a state', onchange: (e) => e.target.value && selectState(e.target.value) },
    h('option', { value: '' }, 'Choose a state…'),
    [...app.states].sort((a, b) => a.name.localeCompare(b.name)).map((s) => h('option', { value: s.code }, s.code === 'FC' ? 'FCT Abuja' : s.name)));
  return h('div', { class: 'section' }, sel);
}

function selectState(code, { fly = true } = {}) {
  app.selected = code;
  app.map.select(code);
  renderState(code);
  showTab('state');
  if (fly) app.map.flyToState(app.byCode[code], app.boundaries);
}

// ---------------------------------------------------------------- places

async function loadPlaces(codes) {
  const rows = [];
  for (const code of codes) {
    if (!app.places.has(code)) app.places.set(code, (await getJSON(`data/places/${code}.json`, { optional: true })) || []);
    rows.push(...app.places.get(code));
  }
  return rows;
}

function showPlacesOnMap(rows) {
  app.map.setPoints('places', rows.map(([kind, name, lat, lon, phone, addr]) => ({
    type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: { kind, name, phone, addr },
  })));
}

// ---------------------------------------------------------------- Near me

const ROUGH_M = 3000; // worse than this means the browser guessed from the network, not GPS
const MANUAL_KEY = 'oju.manual-location.v1';

async function setMe({ lat, lon, accuracy = null, manual = false, label = '' }) {
  document.getElementById('toast').classList.remove('show');
  const where = locateState(lat, lon, app.states, app.boundaries);
  app.me = { lat, lon, accuracy, manual, label, code: where.code, exact: where.exact, at: Date.now() };
  app.map.setPoints('me', [{ type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: {} }]);
  app.map.flyTo(lat, lon, accuracy && accuracy > ROUGH_M ? 9 : 12);
  const codes = [...new Set([...(where.code ? [where.code] : []), ...nearestStates(lat, lon, app.states, 220).slice(0, 4)])];
  showPlacesOnMap(await loadPlaces(codes));
  showTab('near');
}

// Browsers answer quickly with a rough network guess and improve as GPS
// locks on, so Oju listens for a few seconds and keeps the most accurate fix.
function locateMe() {
  if (!('geolocation' in navigator)) { toast('This browser cannot share your location. Set your area instead.'); chooseArea(); return; }
  toast('Finding you… this can take a few seconds outdoors.', 6000);
  let best = null;
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    navigator.geolocation.clearWatch(id);
    clearTimeout(timer);
    if (!best) { toast('Could not get your location. Set your area instead.'); chooseArea(); return; }
    const { latitude: lat, longitude: lon, accuracy } = best.coords;
    try { localStorage.removeItem(MANUAL_KEY); } catch { /* ignore */ }
    setMe({ lat, lon, accuracy });
  };
  const id = navigator.geolocation.watchPosition((pos) => {
    if (!best || pos.coords.accuracy < best.coords.accuracy) best = pos;
    if (pos.coords.accuracy <= 100) finish();
  }, (err) => {
    if (err.code === 1) { done = true; clearTimeout(timer); toast('Location permission was declined. You can set your area instead.'); chooseArea(); }
  }, { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
  const timer = setTimeout(finish, 12000);
}

async function chooseArea() {
  const idx = await ensureAreas();
  const input = h('input', { type: 'search', id: 'me-area', list: 'me-area-options', autocomplete: 'off', placeholder: 'Start typing: Ikorodu, Wuse, Bodija…' });
  const options = h('datalist', { id: 'me-area-options' });
  input.addEventListener('input', () => { clear(options); idx.search(input.value).forEach((a) => options.append(h('option', { value: idx.label(a) }))); });
  const err = h('div', { class: 'small', role: 'alert', style: { color: '#ff8a8a' } });
  const remember = h('input', { type: 'checkbox', id: 'me-remember', checked: true });
  openDialog('Set where you are', h('form', { class: 'stack', onsubmit: (e) => {
    e.preventDefault();
    const a = idx.fromLabel(input.value) || idx.search(input.value, 1)[0];
    if (!a) { err.textContent = 'Pick a place from the list.'; return; }
    const loc = { lat: a.lat, lon: a.lon, manual: true, label: idx.label(a) };
    try { if (remember.checked) localStorage.setItem(MANUAL_KEY, JSON.stringify(loc)); else localStorage.removeItem(MANUAL_KEY); } catch { /* ignore */ }
    $('dialog').close();
    setMe(loc);
  } },
  h('p', { class: 'small muted' }, 'Use this when your phone gives a rough or wrong position. Distances are then measured from the middle of the area you pick.'),
  h('div', { class: 'field' }, h('label', { for: 'me-area' }, 'Your area, town or LGA'), input, options),
  h('label', { class: 'h-row small', for: 'me-remember' }, h('span', {}, 'Remember on this phone'), remember),
  err,
  h('button', { class: 'btn primary', type: 'submit' }, 'Use this area')));
  input.focus();
}

function placeRow({ kind, name, lat, lon, phone, d }) {
  return h('div', { class: 'card place' },
    h('span', { class: `ico ${kind}`, 'aria-hidden': 'true' }, KIND_ABBR[kind] || '•'),
    h('div', {}, h('div', { class: 'label' }, name || `${KIND_TEXT[kind]} (no name on map)`), h('div', { class: 'tiny muted' }, `${KIND_TEXT[kind]} · ${formatKm(d)}${phone ? ` · ${phone}` : ''}`)),
    h('div', { class: 'actions' },
      phone ? h('a', { class: 'btn callbtn', href: telHref(phone), 'aria-label': `Call ${name}` }, svgIcon(ICONS.phone)) : null,
      h('a', { class: 'btn', href: directionsHref(lat, lon), target: '_blank', rel: 'noopener noreferrer', 'aria-label': `Directions to ${name || KIND_TEXT[kind]}` }, svgIcon(ICONS.route))));
}

function contactRow(c, d) {
  return h('div', { class: 'card place' },
    h('span', { class: 'ico contact', 'aria-hidden': 'true' }, (c.name || '?').slice(0, 1).toUpperCase()),
    h('div', {}, h('div', { class: 'label' }, c.name, c.sos ? h('span', { class: 'tag confirmed', style: { 'margin-left': '6px' } }, 'SOS') : null), h('div', { class: 'tiny muted' }, [c.area?.label, d != null ? formatKm(d) : null].filter(Boolean).join(' · '))),
    h('div', { class: 'actions' },
      c.phone ? h('a', { class: 'btn callbtn', href: telHref(c.phone), 'aria-label': `Call ${c.name}` }, svgIcon(ICONS.phone)) : null,
      c.phone && whatsappHref(c.phone) ? h('a', { class: 'btn', href: whatsappHref(c.phone), target: '_blank', rel: 'noopener noreferrer', 'aria-label': `WhatsApp ${c.name}` }, svgIcon(ICONS.chat)) : null));
}

async function renderNear() {
  const panel = clear($('panel-near'));
  if (!app.me) {
    panel.append(
      h('h2', {}, 'What is near me'),
      h('p', { class: 'muted small' }, 'Oju finds the closest police stations, hospitals and fire stations, the emergency lines for your state, alerts around you, and the people in your private contacts who are close by.'),
      h('div', { class: 'notice info' }, 'Your location is used on this phone only. Oju has no server that receives it.'),
      h('div', { class: 'section stack' },
        h('button', { class: 'btn primary block', type: 'button', onclick: () => locateMe() }, 'Use my location'),
        h('button', { class: 'btn block', type: 'button', onclick: () => chooseArea() }, 'Set my area instead')),
      h('div', { class: 'section' }, h('h3', {}, 'Or pick your state'), statePicker()),
    );
    return;
  }
  const { lat, lon, code } = app.me;
  const box = code ? app.live?.states?.[code] : null;
  panel.append(h('div', { class: 'h-row' },
    h('div', {}, h('h2', {}, code ? `You are in ${stateName(code)}` : 'You seem to be outside Nigeria'), h('div', { class: 'tiny muted' }, app.me.manual ? `Set by you: ${app.me.label}` : `Located ${timeAgo(new Date(app.me.at).toISOString())}${app.me.accuracy ? ` · within about ${formatKm(app.me.accuracy / 1000)}` : ''} · ${app.me.lat.toFixed(4)}, ${app.me.lon.toFixed(4)}${app.me.exact ? '' : ' · state is approximate until boundaries load'}`)),
    box ? levelPill(box.level) : null));
  for (const z of zonesNearMe().slice(0, 2)) {
    panel.append(h('div', { class: 'danger section' },
      h('b', {}, `${z.d < 1 ? 'Less than 1 km' : `About ${formatKm(z.d)}`} from a reported incident`),
      h('div', { class: 'small' }, `${z.e.title} · ${z.e.place.name} · reported ${timeAgo(z.e.last_seen)}`),
      h('div', { class: 'small muted' }, 'Locations in news reports are approximate. If you are in danger, call 112.')));
  }
  panel.append(h('div', { class: 'section actions row-wrap' },
    h('button', { class: 'btn danger', type: 'button', onclick: () => openSos('sos') }, 'SOS'),
    h('button', { class: 'btn', type: 'button', onclick: () => openSos('safe') }, "Send \"I'm safe\"")));
  const rough = !app.me.manual && app.me.accuracy > ROUGH_M;
  if (rough) {
    panel.append(h('div', { class: 'notice section' },
      `Your phone only gave a rough position (within about ${formatKm(app.me.accuracy / 1000)}), so this may be the wrong place. `,
      'Turn on GPS or "precise location" for your browser and try again outdoors, or set your area yourself.'));
  }
  panel.append(h('div', { class: 'section actions row-wrap' },
    h('button', { class: `btn${rough ? '' : ''}`, type: 'button', onclick: () => locateMe() }, 'Locate me again'),
    h('button', { class: `btn${rough ? ' primary' : ''}`, type: 'button', onclick: () => chooseArea() }, 'Set my area'),
    code ? h('button', { class: 'btn', type: 'button', onclick: () => selectState(code) }, 'State details') : null));

  // contacts near me
  const csec = h('div', { class: 'section' }, h('h3', {}, 'My contacts nearby'));
  if (!app.vault.exists) csec.append(h('p', { class: 'small muted' }, 'Add people to your private contacts to see who is close. ', h('button', { class: 'btn', type: 'button', onclick: () => showTab('private') }, 'Set up contacts')));
  else if (!app.vault.unlocked) csec.append(h('button', { class: 'btn block', type: 'button', onclick: () => showTab('private') }, 'Unlock contacts to see who is close'));
  else {
    const ranked = app.vault.contacts.filter((c) => c.area).map((c) => ({ c, d: haversineKm(lat, lon, c.area.lat, c.area.lon) })).sort((a, b) => a.d - b.d).slice(0, 8);
    if (!ranked.length) csec.append(h('p', { class: 'small muted' }, 'None of your contacts has an area yet.'));
    ranked.forEach(({ c, d }) => csec.append(contactRow(c, d)));
    if (ranked.length) csec.append(h('p', { class: 'tiny faint' }, 'Distances are to the area you gave each contact, not where they are right now.'));
  }
  panel.append(csec);

  const rows = await loadPlaces([...new Set([...(code ? [code] : []), ...nearestStates(lat, lon, app.states, 220).slice(0, 4)])]);
  const ranked = rows.map(([kind, name, plat, plon, phone]) => ({ kind, name, lat: plat, lon: plon, phone, d: haversineKm(lat, lon, plat, plon) })).sort((a, b) => a.d - b.d);
  const ssec = h('div', { class: 'section' }, h('h3', {}, 'Closest services'));
  if (!ranked.length) ssec.append(h('p', { class: 'small muted' }, 'No police, hospitals or fire stations are mapped near you yet.'));
  for (const kind of ['police', 'hospital', 'fire']) {
    const top = ranked.filter((r) => r.kind === kind).slice(0, 3);
    top.forEach((r) => ssec.append(placeRow(r)));
  }
  ssec.append(h('p', { class: 'tiny faint' }, 'From OpenStreetMap, which volunteers keep up to date. Some places are missing or have no phone number. Call 112 in an emergency.'));
  panel.append(ssec);

  if (code) {
    panel.append(h('div', { class: 'section' }, h('h3', {}, 'Emergency numbers'), hotlineBlock(code)));
    const local = liveEvents().filter((e) => e.states.includes(code))
      .map((e) => ({ e, d: e.place ? haversineKm(lat, lon, e.place.lat, e.place.lon) : null }))
      .sort((a, b) => (a.d ?? 1e9) - (b.d ?? 1e9)).slice(0, 8);
    if (local.length) panel.append(h('div', { class: 'section stack' }, h('h3', {}, `Incidents in ${stateName(code)}`),
      local.map(({ e, d }) => { const c = eventCard(e); if (d != null) c.querySelector('.meta').append(h('span', { class: 'tag' }, `${formatKm(d)} away`)); return c; })));
  }
}


// ---------------------------------------------------------------- 90 days

function stateHistoryBlock(code) {
  const sec = h('div', { class: 'section' }, h('h3', {}, 'Last 90 days'));
  const s = app.summary?.states?.[code];
  if (!s) { sec.append(h('p', { class: 'small muted' }, 'The 90-day record is still being built.')); return sec; }
  sec.append(statsRow(s.totals), h('p', { class: 'small' }, changeText(s.totals)),
    weeklyChart(weekly(s, app.summary.dates, app.summary.coverage)), chartLegend());
  if (s.lgas?.length) {
    sec.append(h('div', { class: 'section' }, h('div', { class: 'label small' }, 'Most affected local government areas'),
      s.lgas.slice(0, 6).map((l) => h('div', { class: 'lga-row' }, h('span', {}, l.name),
        h('span', { class: 'muted' }, [`${l.n} incident${l.n > 1 ? 's' : ''}`, l.k ? `${l.k} killed` : null, l.a ? `${l.a} abducted` : null].filter(Boolean).join(' · '))))));
  }
  const cats = Object.entries(s.cats || {}).slice(0, 4);
  if (cats.length) sec.append(h('div', { class: 'section row-wrap' }, cats.map(([c, n]) => h('span', { class: 'tag' }, `${app.live?.categories?.[c] || c} ${n}`))));
  sec.append(h('p', { class: 'tiny faint' }, coverageNote(app.summary)),
    h('button', { class: 'btn block', type: 'button', onclick: () => showTab('trends') }, 'Compare with other states'));
  return sec;
}

function renderTrends() {
  const panel = clear($('panel-trends'));
  const sm = app.summary;
  if (!sm) { panel.append(h('div', { class: 'empty' }, 'The 90-day record is still being built. Check back after the next update.')); return; }
  const t = sm.national.totals;
  panel.append(
    h('h2', {}, 'Nigeria, last 90 days'),
    h('p', { class: 'small muted' }, changeText(t)),
    statsRow(t),
    weeklyChart(weekly(sm.national, sm.dates, sm.coverage), { height: 140 }),
    chartLegend(),
    h('div', { class: 'section' }, h('h3', {}, 'Compare states'),
      h('p', { class: 'tiny faint' }, 'Tap a column to sort, tap a state to open it. Change compares the last 30 days with the 30 before.'),
      stateTable(sm, app.states, { sort: app.trendSort, onSort: (k) => { app.trendSort = k; renderTrends(); }, onPick: (c) => selectState(c) })),
    h('p', { class: 'tiny faint section' }, coverageNote(sm), ' Counts are of incidents reported in the news, grouped so one event counts once; tolls are the highest number reported.'));
}

// ---------------------------------------------------------------- danger zones

const ZONE_KM = { village: 3, neighbourhood: 2, quarter: 2, suburb: 3, town: 5, city: 6, lga: 8 };

function activeZones(now = Date.now()) {
  return liveEvents().filter((e) => e.place && e.sev >= 2).map((e) => {
    const ageH = (now - Date.parse(e.last_seen)) / 3.6e6;
    const ttl = e.sev >= 3 ? 24 : 12;
    return { e, km: ZONE_KM[e.place.kind] || 4, ageH, strength: Math.max(0, 1 - ageH / ttl) };
  }).filter((z) => z.strength > 0.05);
}

function circle(lat, lon, km, steps = 48) {
  const pts = [];
  for (let i = 0; i <= steps; i++) {
    const a = (i / steps) * 2 * Math.PI;
    const dLat = (km / 111.32) * Math.cos(a);
    const dLon = (km / (111.32 * Math.cos((lat * Math.PI) / 180))) * Math.sin(a);
    pts.push([lon + dLon, lat + dLat]);
  }
  return pts;
}

function updateZones() {
  app.zones = activeZones();
  app.map.setPoints('zones', app.zones.map((z) => ({
    type: 'Feature', geometry: { type: 'Polygon', coordinates: [circle(z.e.place.lat, z.e.place.lon, z.km)] },
    properties: { sev: z.e.sev, strength: Number(z.strength.toFixed(2)), title: z.e.title },
  })));
}

function zonesNearMe() {
  if (!app.me) return [];
  return (app.zones || []).map((z) => ({ ...z, d: haversineKm(app.me.lat, app.me.lon, z.e.place.lat, z.e.place.lon) }))
    .filter((z) => z.d <= z.km + 2).sort((a, b) => a.d - b.d);
}

// ---------------------------------------------------------------- SOS and I'm safe

const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);

function smsHref(numbers, body) {
  const to = numbers.map((n) => String(n).replace(/[^\d+]/g, '')).join(',');
  return `sms:${to}${isIOS ? '&' : '?'}body=${encodeURIComponent(body)}`;
}

function quickFix() {
  if (app.me && (app.me.manual || Date.now() - app.me.at < 10 * 60 * 1000)) return Promise.resolve(app.me);
  if (!('geolocation' in navigator)) return Promise.resolve(app.me || null);
  return new Promise((resolve) => {
    navigator.geolocation.getCurrentPosition((p) => resolve({ lat: p.coords.latitude, lon: p.coords.longitude, accuracy: p.coords.accuracy }),
      () => resolve(app.me || null), { enableHighAccuracy: true, timeout: 8000, maximumAge: 120000 });
  });
}

function placeWords(loc) {
  if (!loc) return '';
  if (loc.label) return loc.label;
  const where = locateState(loc.lat, loc.lon, app.states, app.boundaries);
  return where.code ? stateName(where.code) : '';
}

async function openSos(mode = 'sos') {
  const sos = mode === 'sos';
  const body = h('div', { class: 'stack' });
  openDialog(sos ? 'SOS' : "Tell people you're safe", body);
  if (sos) body.append(h('a', { class: 'btn block big-call sos-call', href: 'tel:112' }, svgIcon(ICONS.phone), 'Call 112'));
  body.append(h('p', { class: 'small muted' }, 'Getting your location…'));
  const loc = await quickFix();
  body.lastChild.remove();
  const time = new Date().toLocaleTimeString('en-NG', { hour: '2-digit', minute: '2-digit' });
  const link = loc ? `https://maps.google.com/?q=${loc.lat.toFixed(5)},${loc.lon.toFixed(5)}` : '';
  const area = placeWords(loc);
  const acc = loc?.accuracy ? ` (accurate to about ${formatKm(loc.accuracy / 1000)})` : loc?.manual ? ' (the area I set, not GPS)' : '';
  const text = sos
    ? `SOS. I need help.${link ? ` My location: ${link}${acc}.` : area ? ` I am around ${area}.` : ''} ${time}. Please call me or send help. (Sent with Oju)`
    : `I'm safe.${area ? ` I'm around ${area}.` : ''} ${time}.${link ? ` My location: ${link}` : ''} (Sent with Oju)`;
  const msg = h('textarea', { id: 'sos-text', 'aria-label': 'Message' });
  msg.value = text;
  body.append(h('div', { class: 'field' }, h('label', { for: 'sos-text' }, 'Message, you can edit it'), msg));
  if (!loc) body.append(h('div', { class: 'notice' }, 'Oju could not get your location, so the message has none. Add where you are before sending.'));

  const actions = h('div', { class: 'stack' });
  body.append(actions);
  if (navigator.share) {
    actions.append(h('button', { class: 'btn block', type: 'button', onclick: () => navigator.share({ text: msg.value }).catch(() => {}) }, 'Share to WhatsApp, a group or any app'));
  }
  const v = app.vault;
  if (!v.exists) {
    actions.append(h('p', { class: 'small muted' }, 'Add your emergency contacts in the Contacts tab and Oju will list them here.'));
  } else if (!v.unlocked) {
    actions.append(h('button', { class: 'btn block', type: 'button', onclick: () => { $('dialog').close(); showTab('private'); } }, 'Unlock contacts to send to your emergency contacts'));
  } else {
    const people = v.contacts.filter((c) => c.sos && c.phone);
    if (!people.length) {
      actions.append(h('p', { class: 'small muted' }, 'None of your contacts is marked as an emergency contact yet. Open a contact and tick "Emergency contact".'));
    } else {
      actions.append(h('a', { class: 'btn primary block', href: smsHref(people.map((c) => c.phone), text), onclick: (e) => { e.currentTarget.href = smsHref(people.map((c) => c.phone), msg.value); } },
        `Text all ${people.length} emergency contact${people.length > 1 ? 's' : ''} by SMS`));
      for (const c of people) {
        const wa = whatsappHref(c.phone);
        actions.append(h('div', { class: 'card call' }, h('span', { class: 'label' }, c.name),
          h('div', { class: 'actions' },
            wa ? h('a', { class: 'btn', href: wa, target: '_blank', rel: 'noopener noreferrer', onclick: (e) => { e.currentTarget.href = `${wa}?text=${encodeURIComponent(msg.value)}`; } }, svgIcon(ICONS.chat), 'WhatsApp') : null,
            h('a', { class: 'btn', href: smsHref([c.phone], text), onclick: (e) => { e.currentTarget.href = smsHref([c.phone], msg.value); } }, 'SMS'),
            h('a', { class: 'btn callbtn', href: telHref(c.phone), 'aria-label': `Call ${c.name}` }, svgIcon(ICONS.phone)))));
      }
    }
  }
  actions.append(h('p', { class: 'tiny faint' }, 'Oju opens WhatsApp or your messages app with the text ready; you press send. Nothing goes through Oju.'));
}

// ---------------------------------------------------------------- Private contacts

async function ensureAreas() {
  if (!app.areaIndex) {
    app.areas = await getJSON('data/areas.json');
    app.areaIndex = new AreaIndex(app.areas, app.states);
  }
  return app.areaIndex;
}

function passphraseForm({ title, hint, action, confirm = false, onSubmit }) {
  const pass = h('input', { type: 'password', autocomplete: confirm ? 'new-password' : 'current-password', minlength: '8', required: true, id: 'vault-pass' });
  const pass2 = confirm ? h('input', { type: 'password', autocomplete: 'new-password', required: true, id: 'vault-pass2' }) : null;
  const err = h('div', { class: 'small', style: { color: '#ff8a8a' }, role: 'alert' });
  const btn = h('button', { class: 'btn primary block', type: 'submit' }, action);
  const form = h('form', { class: 'stack', onsubmit: async (e) => {
    e.preventDefault();
    err.textContent = '';
    if (confirm && pass.value !== pass2.value) { err.textContent = 'The two passphrases do not match.'; return; }
    btn.disabled = true; btn.textContent = 'Working…';
    try { await onSubmit(pass.value); } catch (ex) { err.textContent = ex.message; btn.disabled = false; btn.textContent = action; }
  } },
  h('h2', {}, title), h('p', { class: 'small muted' }, hint),
  h('div', { class: 'field' }, h('label', { for: 'vault-pass' }, 'Passphrase'), pass),
  confirm ? h('div', { class: 'field' }, h('label', { for: 'vault-pass2' }, 'Type it again'), pass2) : null,
  err, btn);
  return form;
}

function contactEditor(existing = null) {
  const idx = app.areaIndex;
  const name = h('input', { type: 'text', id: 'c-name', required: true, maxlength: '80', value: existing?.name || '', autocomplete: 'off' });
  const phone = h('input', { type: 'tel', id: 'c-phone', maxlength: '24', value: existing?.phone || '', autocomplete: 'off', placeholder: '0803 000 0000' });
  const listId = 'area-options';
  const area = h('input', { type: 'search', id: 'c-area', list: listId, maxlength: '80', value: existing?.area?.label || '', autocomplete: 'off', placeholder: 'Start typing: Lekki, Wuse, Bodija…' });
  const options = h('datalist', { id: listId });
  area.addEventListener('input', () => {
    clear(options);
    idx.search(area.value).forEach((a) => options.append(h('option', { value: idx.label(a) })));
  });
  const note = h('input', { type: 'text', id: 'c-note', maxlength: '120', value: existing?.note || '', placeholder: 'Optional, e.g. cousin, mechanic' });
  const sos = h('input', { type: 'checkbox', id: 'c-sos', checked: !!existing?.sos });
  const err = h('div', { class: 'small', role: 'alert', style: { color: '#ff8a8a' } });
  const form = h('form', { class: 'stack', onsubmit: async (e) => {
    e.preventDefault();
    let picked = null;
    if (area.value.trim()) {
      picked = idx.fromLabel(area.value) || idx.search(area.value, 1)[0];
      if (!picked) { err.textContent = 'Pick an area from the list so it can go on the map.'; return; }
    }
    await app.vault.upsert({ id: existing?.id, name: name.value.trim(), phone: phone.value.trim(), note: note.value.trim(), sos: sos.checked,
      area: picked ? { label: idx.label(picked), s: picked.s, lat: picked.lat, lon: picked.lon } : null });
    $('dialog').close();
    toast('Saved on this phone, encrypted.');
  } },
  h('div', { class: 'field' }, h('label', { for: 'c-name' }, 'Name'), name),
  h('div', { class: 'field' }, h('label', { for: 'c-phone' }, 'Phone'), phone),
  h('div', { class: 'field' }, h('label', { for: 'c-area' }, 'Area they live or work in'), area, options),
  h('div', { class: 'field' }, h('label', { for: 'c-note' }, 'Note'), note),
  h('label', { class: 'h-row small', for: 'c-sos' }, h('span', {}, 'Emergency contact: gets your SOS and "I\'m safe" messages'), sos),
  err,
  h('div', { class: 'actions' },
    h('button', { class: 'btn primary', type: 'submit' }, 'Save'),
    existing ? h('button', { class: 'btn danger', type: 'button', onclick: async () => { await app.vault.remove(existing.id); $('dialog').close(); toast('Deleted.'); } }, 'Delete') : null));
  openDialog(existing ? 'Edit contact' : 'Add contact', form);
  name.focus();
}

async function importContacts(list) {
  const idx = await ensureAreas();
  const rows = [];
  for (const c of list) {
    const phone = (c.phones || [])[0] || '';
    if (!c.name && !phone) continue;
    const a = idx.guess(c.address);
    rows.push({ name: (c.name || phone).slice(0, 80), phone: phone.slice(0, 24), note: (c.note || '').slice(0, 120),
      area: a ? { label: a.approx ? `${idx.label(a)} (approx.)` : idx.label(a), s: a.s, lat: a.lat, lon: a.lon } : null });
  }
  await app.vault.addMany(rows);
  const placed = rows.filter((r) => r.area).length;
  toast(`Imported ${rows.length}. ${placed} placed on the map, ${rows.length - placed} need an area.`, 4200);
}

async function renderPrivate() {
  const panel = clear($('panel-private'));
  const v = app.vault;
  if (!v.exists) {
    panel.append(passphraseForm({
      title: 'Your private contacts',
      hint: 'Give people an area and Oju shows who is close to you. The list is encrypted on this phone with your passphrase and never uploaded. If you forget the passphrase the list cannot be recovered.',
      action: 'Create encrypted contacts', confirm: true,
      onSubmit: async (p) => { await v.create(p); await ensureAreas(); },
    }));
    return;
  }
  if (!v.unlocked) {
    panel.append(passphraseForm({
      title: 'Contacts are locked', hint: 'Enter your passphrase. Oju locks them again after 10 minutes without use.',
      action: 'Unlock', onSubmit: async (p) => { await v.unlock(p); await ensureAreas(); },
    }), h('div', { class: 'section' }, h('button', { class: 'btn danger block', type: 'button', onclick: () => {
      if (window.confirm('Delete the encrypted contacts on this phone? This cannot be undone.')) { v.wipe(); toast('Contacts deleted from this phone.'); }
    } }, 'Forgot passphrase: delete and start again')));
    return;
  }
  await ensureAreas();
  const file = h('input', { type: 'file', accept: '.vcf,text/vcard,text/x-vcard', hidden: true, onchange: async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) { toast('That file is too large.'); return; }
    await importContacts(parseVCards(await f.text()));
    e.target.value = '';
  } });
  const backupIn = h('input', { type: 'file', accept: '.json,application/json', hidden: true, onchange: async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    try {
      const pass = window.prompt('Passphrase used for this backup');
      if (!pass) return;
      const n = await v.importBackup(JSON.parse(await f.text()), pass);
      toast(`Restored ${n} contacts.`);
    } catch (ex) { toast(ex.message); }
    e.target.value = '';
  } });

  panel.append(
    h('div', { class: 'h-row' }, h('h2', {}, `Contacts (${v.contacts.length})`), h('button', { class: 'btn', type: 'button', onclick: () => v.lock() }, 'Lock')),
    h('div', { class: 'notice good section' }, 'Encrypted on this phone. Not uploaded anywhere.'),
    h('div', { class: 'section row-wrap' },
      h('button', { class: 'btn primary', type: 'button', onclick: () => contactEditor() }, 'Add'),
      contactPickerSupported() ? h('button', { class: 'btn', type: 'button', onclick: async () => {
        try { await importContacts(await pickContacts()); } catch (ex) { if (ex.name !== 'AbortError') toast('Could not open your contacts.'); }
      } }, 'Pick from phone') : null,
      h('button', { class: 'btn', type: 'button', onclick: () => file.click() }, 'Import .vcf'), file),
    contactPickerSupported() ? null : h('p', { class: 'tiny faint' }, 'To bring in many at once, export your contacts as a .vcf file (on iPhone: Contacts, select, Share; on Android: Contacts, Export) and import it here.'),
  );

  const needs = v.contacts.filter((c) => !c.area);
  const placed = v.contacts.filter((c) => c.area).sort((a, b) => a.name.localeCompare(b.name));
  const search = h('input', { type: 'search', placeholder: 'Search contacts', 'aria-label': 'Search contacts' });
  const list = h('div', { class: 'stack section' });
  const draw = () => {
    clear(list);
    const q = search.value.trim().toLowerCase();
    const rows = [...needs, ...placed].filter((c) => !q || c.name.toLowerCase().includes(q) || (c.area?.label || '').toLowerCase().includes(q));
    for (const c of rows.slice(0, 200)) {
      const row = contactRow(c, app.me && c.area ? haversineKm(app.me.lat, app.me.lon, c.area.lat, c.area.lon) : null);
      if (!c.area) row.querySelector('.tiny').textContent = 'Needs an area to show on the map';
      row.addEventListener('click', (e) => { if (!e.target.closest('a')) contactEditor(c); });
      row.classList.add('click');
      list.append(row);
    }
    if (!rows.length) list.append(h('div', { class: 'empty' }, v.contacts.length ? 'No match.' : 'No contacts yet.'));
  };
  search.addEventListener('input', draw);
  draw();
  panel.append(h('div', { class: 'section' }, search), list);

  panel.append(h('details', { class: 'section card' }, h('summary', {}, 'Backup and security'),
    h('div', { class: 'stack section' },
      h('button', { class: 'btn', type: 'button', onclick: async () => {
        const box = await v.exportBackup();
        const url = URL.createObjectURL(new Blob([JSON.stringify(box)], { type: 'application/json' }));
        const a = h('a', { href: url, download: `oju-contacts-${new Date().toISOString().slice(0, 10)}.json` });
        document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000);
      } }, 'Download encrypted backup'),
      h('button', { class: 'btn', type: 'button', onclick: () => backupIn.click() }, 'Restore a backup'), backupIn,
      h('button', { class: 'btn', type: 'button', onclick: async () => {
        const next = window.prompt('New passphrase (8 characters or more)');
        if (!next) return;
        try { await v.changePassphrase(next); toast('Passphrase changed.'); } catch (ex) { toast(ex.message); }
      } }, 'Change passphrase'),
      h('button', { class: 'btn danger', type: 'button', onclick: () => {
        if (window.confirm('Delete every contact on this phone? This cannot be undone.')) { v.wipe(); toast('Deleted.'); }
      } }, 'Delete all contacts'))));
}

function updateContactLayer() {
  const show = app.vault.unlocked && app.layers.contacts;
  app.map.setPoints('contacts', show ? app.vault.contacts.filter((c) => c.area).map((c) => ({
    type: 'Feature', geometry: { type: 'Point', coordinates: [c.area.lon, c.area.lat] }, properties: { id: c.id, name: c.name, area: c.area.label },
  })) : []);
}


// ---------------------------------------------------------------- watch list and notifications
// Notifications here only work while Oju is open or in a background tab. A
// static site has no server to wake a closed app, which is what the Telegram
// channel is for.

function watchButton(code) {
  const on = app.settings.watched.includes(code);
  return h('button', { class: `btn${on ? ' primary' : ''}`, type: 'button', 'aria-pressed': String(on), onclick: () => toggleWatch(code) },
    on ? `Watching ${stateName(code)}` : `Watch ${stateName(code)}`);
}

async function toggleWatch(code) {
  const list = new Set(app.settings.watched);
  if (list.has(code)) list.delete(code); else list.add(code);
  app.settings.watched = [...list];
  if (list.has(code) && !app.settings.notify && 'Notification' in window && Notification.permission !== 'denied') {
    const ok = await Notification.requestPermission();
    app.settings.notify = ok === 'granted';
  }
  markSeen();
  saveSettings();
  toast(list.has(code) ? `Watching ${stateName(code)}.${app.settings.notify ? ' You will be notified while Oju is open.' : ''}` : `Stopped watching ${stateName(code)}.`);
  if (app.selected) renderState(app.selected);
}

function markSeen() {
  const ids = liveEvents().flatMap((e) => e.story_ids || [e.id]);
  app.settings.seen = [...new Set([...app.settings.seen, ...ids])].slice(-1500);
}

async function checkWatched() {
  const watched = new Set(app.settings.watched);
  if (!watched.size) return;
  const seen = new Set(app.settings.seen);
  const fresh = liveEvents().filter((e) => e.sev >= 2 && e.states.some((c) => watched.has(c)) && !(e.story_ids || [e.id]).some((id) => seen.has(id)));
  markSeen();
  saveSettings();
  if (!fresh.length || !app.settings.notify || !('Notification' in window) || Notification.permission !== 'granted') return;
  const reg = await navigator.serviceWorker?.getRegistration?.();
  for (const e of fresh.slice(0, 3)) {
    const title = `${e.place?.name ? `${e.place.name}, ` : ''}${stateName(e.states[0])}`;
    const body = [casualtyText(e.casualties), e.title].filter(Boolean).join(' · ');
    const opts = { body, tag: e.id, icon: 'icons/oju-192.png', data: { url: `./#${e.states[0]}` } };
    try { if (reg) await reg.showNotification(title, opts); else new Notification(title, opts); } catch { /* blocked */ }
  }
}

function alertsSection() {
  const tg = app.config?.telegram_url;
  const chips = h('div', { class: 'row-wrap' }, [...app.states].sort((a, b) => a.name.localeCompare(b.name)).map((st) => {
    const on = app.settings.watched.includes(st.code);
    return h('button', { class: 'chip small', type: 'button', 'aria-pressed': String(on), onclick: async (ev) => {
      await toggleWatch(st.code); ev.target.setAttribute('aria-pressed', String(app.settings.watched.includes(st.code)));
    } }, st.code === 'FC' ? 'FCT' : st.name);
  }));
  return h('div', { class: 'stack' },
    tg ? h('a', { class: 'btn primary block', href: tg, target: '_blank', rel: 'noopener noreferrer' }, 'Join the Oju alerts channel on Telegram') : null,
    h('p', { class: 'tiny faint' }, tg ? 'Telegram sends serious incidents to your phone even when Oju is closed. Search the channel for a state, like #Benue.' : 'A Telegram alerts channel is not connected yet.'),
    h('div', { class: 'label small' }, 'States you watch'),
    chips,
    h('p', { class: 'tiny faint' }, 'Oju notifies you about new serious incidents in these states while it is open on your phone or in a browser tab.'));
}

// ---------------------------------------------------------------- layers, dialogs, freshness

const LAYERS = [
  { id: 'alerts', label: 'Alerts', sw: '#ef4b4b', layers: ['states-fill', 'bubbles', 'bubble-count', 'events'] },
  { id: 'disasters', label: 'Disasters', sw: '#4d9fff', layers: ['disasters'] },
  { id: 'fires', label: 'Fires', sw: '#ff8a3d', layers: ['fires'] },
  { id: 'traffic', label: 'Traffic', sw: '#f0a531' },
  { id: 'services', label: 'Police & hospitals', sw: '#1fb978', layers: ['places'] },
  { id: 'contacts', label: 'My contacts', sw: '#a78bfa', layers: ['contacts'] },
];

function renderLayerChips() {
  const nav = clear($('layers'));
  for (const l of LAYERS) {
    nav.append(h('button', { class: 'chip', type: 'button', 'aria-pressed': String(app.layers[l.id]), onclick: () => toggleLayer(l.id) },
      h('span', { class: 'sw', style: { background: l.sw } }), l.label));
  }
}

const trafficKey = () => app.settings.tomtomKey || app.config?.tomtom_key || '';

function toggleLayer(id) {
  if (id === 'traffic' && !app.layers.traffic && !trafficKey()) {
    openSettings('Traffic needs a free TomTom key. Paste it below; it stays on this device.');
    return;
  }
  app.layers[id] = !app.layers[id];
  const def = LAYERS.find((l) => l.id === id);
  if (id === 'traffic') app.map.setTraffic(trafficKey(), app.layers.traffic);
  else if (def.layers) app.map.setVisible(def.layers, app.layers[id]);
  if (id === 'contacts') updateContactLayer();
  if (id === 'fires' && app.layers.fires && !(app.live?.fires || []).length) {
    const st = app.live?.sources?.find((s) => s.id === 'firms');
    toast(st?.status === 'ok' ? 'No fires detected in the last day.' : 'Fire data is not connected yet.');
  }
  renderLayerChips();
}

function openDialog(title, body) {
  $('dialog-title').textContent = title;
  clear($('dialog-body')).append(body);
  if (!$('dialog').open) $('dialog').showModal();
}

function openSources() {
  const src = app.live?.sources || [];
  openDialog('Where the data comes from', h('div', { class: 'stack' },
    h('p', { class: 'small muted' }, `Last collected ${timeAgo(app.live.generated_at)} (${new Date(app.live.generated_at).toLocaleString()}). Oju collects every 30 minutes.`),
    h('div', { class: 'sources-list' }, src.map((s) => h('div', { class: 'src' },
      h('span', { class: `dot ${s.status}` }),
      h('div', {}, h('a', { href: s.url, target: '_blank', rel: 'noopener noreferrer' }, s.name), s.note ? h('div', { class: 'tiny faint' }, s.note) : null),
      h('span', { class: 'tiny muted' }, s.status === 'ok' ? `${s.count}` : s.status)))),
    h('p', { class: 'tiny faint' }, `State boundaries: ${app.live.boundaries === 'exact' ? 'geoBoundaries (CC BY 4.0)' : 'not loaded yet, states are placed by nearest capital'}. Areas for contacts: nigeria-lga-data (MIT). Map: OpenFreeMap and OpenStreetMap.`)));
}

function openSettings(message) {
  const key = h('input', { type: 'password', id: 's-key', value: app.settings.tomtomKey, autocomplete: 'off', placeholder: 'Paste your TomTom API key' });
  const saver = h('input', { type: 'checkbox', id: 's-saver', checked: app.settings.dataSaver });
  openDialog('Settings', h('div', { class: 'stack' },
    message ? h('div', { class: 'notice info' }, message) : null,
    h('div', { class: 'field' }, h('label', { for: 's-key' }, 'Traffic (TomTom key)'), key,
      h('span', { class: 'tiny faint' }, app.config?.tomtom_key ? 'Traffic already works on this site. Add your own key only if you want to use your own TomTom quota.' : 'Free at developer.tomtom.com. The key is kept in this browser and sent only to TomTom with map tiles.')),
    h('label', { class: 'h-row small', for: 's-saver' }, h('span', {}, 'Data saver: hide news pictures'), saver),
    h('details', { class: 'card', open: app.settings.watched.length ? null : true }, h('summary', {}, 'Alerts'), h('div', { class: 'section' }, alertsSection())),
    h('button', { class: 'btn primary', type: 'button', onclick: () => {
      app.settings.tomtomKey = key.value.trim();
      app.settings.dataSaver = saver.checked;
      saveSettings();
      if (app.settings.tomtomKey && message) { app.layers.traffic = true; }
      app.map.setTraffic(trafficKey(), app.layers.traffic);
      renderLayerChips(); renderNow(); if (app.selected) renderState(app.selected);
      $('dialog').close();
    } }, 'Save'),
    h('details', { class: 'card' }, h('summary', {}, 'About Oju and your privacy'),
      h('div', { class: 'small muted stack section' },
        h('p', {}, 'Oju shows public information only: news headlines from Nigerian newsrooms, the GDELT news index, Open-Meteo weather, NASA satellite fire detections, GDACS disaster alerts, Cloudflare Radar internet outages and OpenStreetMap places.'),
        h('p', {}, 'Your location and your contacts stay on this device. Oju is a static website with no accounts, no analytics and no server that receives your data.'),
        h('p', {}, 'Oju does not track people and has no access to cameras, phones or private systems.'),
        h('a', { href: 'https://github.com/thespaceio/oju', target: '_blank', rel: 'noopener noreferrer' }, 'Source code on GitHub')))));
}

function updateFreshness() {
  const live = app.live;
  const dot = $('fresh-dot');
  dot.className = 'dot';
  if (!live) { $('fresh-text').textContent = 'Live data unavailable'; dot.classList.add('down'); return; }
  const ageMin = (Date.now() - Date.parse(live.generated_at)) / 60000;
  const src = live.sources;
  const ok = src.filter((s) => s.status === 'ok').length;
  dot.classList.add(ageMin < 50 ? 'live' : ageMin < 180 ? 'stale' : 'down');
  $('fresh-text').textContent = `${ageMin < 50 ? 'Live' : 'Updated'} ${timeAgo(live.generated_at)} · ${ok}/${src.length} sources`;
}

// ---------------------------------------------------------------- boot

async function refresh() {
  try {
    const live = await getJSON('data/live.json');
    app.live = live;
    app.summary = (await getJSON('data/history/summary.json', { optional: true })) || app.summary;
    renderNow();
    if (app.tab === 'trends') renderTrends();
    if (app.selected) renderState(app.selected);
    updateFreshness();
    await app.map.setStates(app.states, live, app.boundaries);
    if (app.selected) app.map.select(app.selected);
    app.map.setPoints('events', liveEvents().filter((e) => e.place).map((e) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [e.place.lon, e.place.lat] },
      properties: { id: e.id, sev: e.sev, title: e.title, place: e.place.name, toll: casualtyText(e.casualties), n: e.n_outlets, state: e.states[0] || '' } })));
    checkWatched();
    updateZones();
    app.map.setPoints('fires', (live.fires || []).map(([lat, lon, state, when, frp]) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: { state, when, frp } })));
    app.map.setPoints('disasters', (live.disasters || []).filter((d) => d.lat != null).map((d) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [d.lon, d.lat] }, properties: { name: d.name, level: d.level, url: d.url || '' } })));
  } catch (e) {
    console.warn(e);
    if (!app.live) clear($('panel-now')).append(h('div', { class: 'empty' }, 'Could not load live data. Check your connection; Oju will try again.'));
  }
  updateFreshness();
}

async function boot() {
  app.map = new OjuMap($('map'), {
    onStateClick: (code) => selectState(code, { fly: false }),
    onPlaceClick: (layer, p, coords) => {
      if (layer === 'places') {
        app.map.popup(coords, [h('div', { class: 'popup-title' }, p.name || KIND_TEXT[p.kind]), h('div', { class: 'popup-sub' }, [KIND_TEXT[p.kind], p.phone, p.addr].filter(Boolean).join(' · ')),
          h('div', { class: 'actions section' }, p.phone ? callButton(p.phone) : null, h('a', { class: 'btn', href: directionsHref(coords[1], coords[0]), target: '_blank', rel: 'noopener noreferrer' }, 'Directions'))]);
      } else if (layer === 'contacts') {
        const c = app.vault.contacts?.find((x) => x.id === p.id);
        if (c) app.map.popup(coords, [h('div', { class: 'popup-title' }, c.name), h('div', { class: 'popup-sub' }, c.area?.label || ''), h('div', { class: 'actions section' }, c.phone ? callButton(c.phone) : null)]);
      } else if (layer === 'events') {
        app.map.popup(coords, [h('div', { class: 'popup-title' }, p.title), h('div', { class: 'popup-sub' }, [p.place, p.toll, p.n > 1 ? `${p.n} outlets` : null].filter(Boolean).join(' · ')),
          p.state ? h('button', { class: 'btn section', type: 'button', onclick: () => selectState(p.state, { fly: false }) }, 'Open state') : null]);
      } else if (layer === 'disasters') {
        app.map.popup(coords, [h('div', { class: 'popup-title' }, p.name), h('div', { class: 'popup-sub' }, `GDACS ${p.level} alert`), p.url ? h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, 'Report') : null]);
      } else if (layer === 'fires') {
        app.map.popup(coords, [h('div', { class: 'popup-title' }, 'Satellite fire detection'), h('div', { class: 'popup-sub' }, `${timeAgo(p.when)} · ${p.frp} MW radiative power · NASA FIRMS`)]);
      }
    },
  });

  document.querySelectorAll('.tab').forEach((t) => t.addEventListener('click', () => showTab(t.dataset.tab)));
  $('grip').addEventListener('click', () => {
    const order = ['peek', 'half', 'full'];
    setSheet(order[(order.indexOf($('sheet').dataset.size || 'peek') + 1) % 3]);
  });
  $('locate').addEventListener('click', () => locateMe());
  $('sos').addEventListener('click', () => openSos('sos'));
  $('open-settings').addEventListener('click', () => openSettings());
  $('freshness').addEventListener('click', () => app.live && openSources());
  $('dialog-close').addEventListener('click', () => $('dialog').close());
  for (const ev of ['pointerdown', 'keydown']) document.addEventListener(ev, () => app.vault.touch(), { passive: true });
  app.vault.onChange(() => { updateContactLayer(); if (app.tab === 'private') renderPrivate(); if (app.tab === 'near') renderNear(); });

  renderLayerChips();
  setSheet('peek');
  renderNow();
  app.map.setVisible('fires', app.layers.fires);

  const [states, boundaries, hotlines, config] = await Promise.all([
    getJSON('data/states.json'),
    getJSON('data/states.geojson', { optional: true }),
    getJSON('data/hotlines.json', { optional: true }),
    getJSON('data/config.json', { optional: true }),
  ]);
  app.config = config || {};
  app.states = states;
  app.byCode = Object.fromEntries(states.map((s) => [s.code, s]));
  app.boundaries = boundaries;
  app.hotlines = hotlines;
  renderState(null);
  if (trafficKey() && app.layers.traffic) app.map.setTraffic(trafficKey(), true);
  await refresh();
  setInterval(refresh, 5 * 60 * 1000);
  setInterval(updateFreshness, 60 * 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });

  try {
    const saved = JSON.parse(localStorage.getItem(MANUAL_KEY) || 'null');
    if (saved && Number.isFinite(saved.lat) && Number.isFinite(saved.lon)) {
      const where = locateState(saved.lat, saved.lon, app.states, app.boundaries);
      app.me = { ...saved, code: where.code, exact: where.exact, at: Date.now() };
      app.map.setPoints('me', [{ type: 'Feature', geometry: { type: 'Point', coordinates: [saved.lon, saved.lat] }, properties: {} }]);
    }
  } catch { /* ignore */ }

  const hash = location.hash.slice(1).toUpperCase();
  if (app.byCode[hash]) selectState(hash);

  if ('serviceWorker' in navigator && location.protocol === 'https:') navigator.serviceWorker.register('sw.js').catch(() => {});
}

boot();
