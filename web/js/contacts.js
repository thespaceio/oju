// Reading contacts in (vCard files and the Contact Picker) and matching each
// one to a Nigerian area so it can sit on the map.

export function unfold(text) {
  return text.replace(/\r\n/g, '\n').replace(/\n[ \t]/g, '');
}

function decodeValue(v) {
  return v.replace(/\\n/gi, ' ').replace(/\\,/g, ',').replace(/\\;/g, ';').replace(/\\\\/g, '\\').trim();
}

function decodeQP(v) {
  try {
    const bytes = v.replace(/=\r?\n/g, '').replace(/=([0-9A-F]{2})/gi, (_, x) => String.fromCharCode(parseInt(x, 16)));
    return decodeURIComponent(escape(bytes));
  } catch { return v; }
}

export function parseVCards(text) {
  const out = [];
  let cur = null;
  for (const raw of unfold(text).split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    const up = line.toUpperCase();
    if (up === 'BEGIN:VCARD') { cur = { name: '', phones: [], address: '', note: '' }; continue; }
    if (up === 'END:VCARD') {
      if (cur && (cur.name || cur.phones.length)) out.push(cur);
      cur = null;
      continue;
    }
    if (!cur) continue;
    const idx = line.indexOf(':');
    if (idx < 0) continue;
    const head = line.slice(0, idx);
    let value = line.slice(idx + 1);
    if (/ENCODING=QUOTED-PRINTABLE/i.test(head)) value = decodeQP(value);
    const prop = head.split(';')[0].split('.').pop().toUpperCase();
    if (prop === 'FN') cur.name = decodeValue(value);
    else if (prop === 'N' && !cur.name) {
      const [last, first] = value.split(';');
      cur.name = decodeValue(`${first || ''} ${last || ''}`);
    } else if (prop === 'TEL') {
      const tel = value.replace(/^tel:/i, '').trim();
      if (tel && !cur.phones.includes(tel)) cur.phones.push(tel);
    } else if (prop === 'ADR') {
      const parts = value.split(';').map(decodeValue).filter(Boolean);
      cur.address = parts.join(', ');
    } else if (prop === 'NOTE') cur.note = decodeValue(value).slice(0, 200);
  }
  return out;
}

const norm = (s) => s.toLowerCase().normalize('NFKD').replace(/[^\p{L}\p{N} ]+/gu, ' ').replace(/\s+/g, ' ').trim();

export class AreaIndex {
  constructor(areas, states) {
    this.areas = areas;
    this.states = states;
    this.byName = new Map();
    for (const a of areas) {
      const k = norm(a.n);
      if (!this.byName.has(k)) this.byName.set(k, []);
      this.byName.get(k).push(a);
    }
    this.stateByName = new Map(states.map((s) => [norm(s.name), s]));
    this.stateByName.set('fct', states.find((s) => s.code === 'FC'));
    this.stateByName.set('abuja', states.find((s) => s.code === 'FC'));
  }

  label(area) {
    const st = this.states.find((s) => s.code === area.s);
    return `${area.n}, ${st ? (st.code === 'FC' ? 'FCT' : st.name) : area.s}`;
  }

  search(query, limit = 8) {
    const q = norm(query || '');
    if (q.length < 2) return [];
    const starts = [];
    const contains = [];
    for (const a of this.areas) {
      const n = norm(a.n);
      if (n.startsWith(q)) starts.push(a);
      else if (n.includes(q)) contains.push(a);
    }
    return [...starts, ...contains].slice(0, limit);
  }

  fromLabel(label) {
    const [name, stateName] = String(label || '').split(',').map((s) => s.trim());
    const list = this.byName.get(norm(name || '')) || [];
    if (!list.length) return null;
    if (stateName) {
      const st = this.stateByName.get(norm(stateName));
      const hit = list.find((a) => a.s === st?.code);
      if (hit) return hit;
    }
    return list.length === 1 ? list[0] : null;
  }

  // Best guess from a free-text address. Returns null when unsure.
  guess(address) {
    if (!address) return null;
    const text = ` ${norm(address)} `;
    let stateHint = null;
    for (const [k, s] of this.stateByName) if (s && text.includes(` ${k} `)) { stateHint = s.code; break; }
    let best = null;
    for (const [k, list] of this.byName) {
      if (k.length < 3 || !text.includes(` ${k} `)) continue;
      const pick = list.find((a) => !stateHint || a.s === stateHint) || (list.length === 1 ? list[0] : null);
      if (pick && (!best || k.length > norm(best.n).length)) best = pick;
    }
    if (best) return best;
    if (stateHint) {
      const st = this.states.find((s) => s.code === stateHint);
      return { n: st.capital, s: st.code, lat: st.lat, lon: st.lon, approx: true };
    }
    return null;
  }
}

export function contactPickerSupported() {
  return 'contacts' in navigator && 'ContactsManager' in window;
}

export async function pickContacts() {
  const props = await navigator.contacts.getProperties();
  const want = ['name', 'tel', ...(props.includes('address') ? ['address'] : [])];
  const picked = await navigator.contacts.select(want, { multiple: true });
  return picked.map((p) => {
    const a = (p.address || [])[0];
    const address = a ? [a.addressLine?.join(' '), a.dependentLocality, a.city, a.region].filter(Boolean).join(', ') : '';
    return { name: (p.name || [])[0] || '', phones: p.tel || [], address, note: '' };
  });
}
