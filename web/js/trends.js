// 90-day views: weekly bars, totals, the 30-day change and the state table.
import { h } from './dom.js';

const NS = 'http://www.w3.org/2000/svg';

function svg(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, String(v));
  for (const k of kids) if (k) el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return el;
}

// Daily arrays to 13 weeks, newest week last; the first week may be short.
export function weekly(series, dates, coverage) {
  const weeks = [];
  for (let end = dates.length; end > 0; end -= 7) {
    const start = Math.max(0, end - 7);
    const sum = (k) => series[k].slice(start, end).reduce((a, b) => a + b, 0);
    const cov = coverage ? coverage.slice(start, end) : [];
    weeks.unshift({
      from: dates[start], to: dates[end - 1], n: sum('n'), s3: sum('s3'), k: sum('k'), a: sum('a'),
      live: cov.includes('live'), filled: cov.some((c) => c !== 'none'),
    });
  }
  return weeks;
}

const fmtDay = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString('en-NG', { day: 'numeric', month: 'short' });

export function weeklyChart(weeks, { height = 120, label = 'incidents' } = {}) {
  const w = 340;
  const pad = { l: 4, r: 4, t: 16, b: 18 };
  const max = Math.max(1, ...weeks.map((x) => x.n));
  const bw = (w - pad.l - pad.r) / weeks.length;
  const inner = height - pad.t - pad.b;
  const chart = svg('svg', { viewBox: `0 0 ${w} ${height}`, class: 'chart', role: 'img', 'aria-label': `Weekly ${label} over the last 90 days` });
  weeks.forEach((wk, i) => {
    const x = pad.l + i * bw + 2;
    const bh = (wk.n / max) * inner;
    const dh = (wk.s3 / max) * inner;
    const y = pad.t + inner - bh;
    const g = svg('g', {}, svg('title', {}, `${fmtDay(wk.from)} to ${fmtDay(wk.to)}: ${wk.n} ${label}, ${wk.s3} with deaths or abductions, ${wk.k} killed, ${wk.a} abducted${wk.live ? '' : ' (filled in from the news archive)'}`));
    g.append(svg('rect', { x, y, width: bw - 4, height: Math.max(bh, wk.n ? 1.5 : 0), rx: 2, class: wk.live ? 'bar-all' : 'bar-all filled' }));
    if (dh) g.append(svg('rect', { x, y: pad.t + inner - dh, width: bw - 4, height: dh, rx: 2, class: 'bar-deadly' }));
    if (i === weeks.length - 1 || i % 4 === 0) g.append(svg('text', { x: x + (bw - 4) / 2, y: height - 4, 'text-anchor': 'middle', class: 'axis' }, fmtDay(wk.from)));
    chart.append(g);
  });
  chart.append(svg('text', { x: pad.l, y: 11, class: 'axis' }, `${max} max a week`));
  return chart;
}

export function changeText(t) {
  if (!t || (t.last30 === 0 && t.prev30 === 0)) return 'No reported incidents in the last 60 days';
  if (t.change30 === null) return `${t.last30} in the last 30 days, none in the 30 before`;
  if (t.change30 === 0) return `${t.last30} in the last 30 days, the same as the 30 before`;
  const dir = t.change30 > 0 ? 'up' : 'down';
  return `${t.last30} in the last 30 days, ${dir} ${Math.abs(t.change30)}% on the 30 before`;
}

export function statsRow(t) {
  return h('div', { class: 'summary-grid four' },
    h('div', { class: 'stat' }, h('b', {}, t.n), h('span', {}, 'incidents')),
    h('div', { class: 'stat alert' }, h('b', {}, t.s3), h('span', {}, 'with deaths or kidnaps')),
    h('div', { class: 'stat' }, h('b', {}, t.k), h('span', {}, 'reported killed')),
    h('div', { class: 'stat' }, h('b', {}, t.a), h('span', {}, 'reported abducted')));
}

export function chartLegend() {
  return h('div', { class: 'legend tiny' },
    h('span', {}, h('i', { class: 'l-bar' }), 'Incidents a week'),
    h('span', {}, h('i', { class: 'l-deadly' }), 'With deaths or abductions'),
    h('span', {}, h('i', { class: 'l-filled' }), 'Filled in from the news archive'));
}

export function coverageNote(summary) {
  const days = summary.coverage.filter((c) => c === 'live').length;
  const filled = summary.coverage.filter((c) => c === 'backfill').length;
  const missing = summary.coverage.filter((c) => c === 'none').length;
  const parts = [`Oju's own live record covers ${days} of the last 90 days`];
  if (filled) parts.push(`${filled} earlier days are filled in from the GDELT news index, which has fewer sources, so those weeks undercount`);
  if (missing) parts.push(`${missing} days are not filled in yet`);
  return `${parts.join('; ')}. When one attack is reported many times with a rising toll, Oju counts it once at the highest figure, so treat totals as "at least", not an official count. Rural areas are under-reported everywhere, so a quiet state is not proof it is safe.`;
}

const SORTS = {
  n: { label: 'Incidents', get: (t) => t.n },
  s3: { label: 'Deadly', get: (t) => t.s3 },
  k: { label: 'Killed', get: (t) => t.k },
  a: { label: 'Abducted', get: (t) => t.a },
  change: { label: 'Change', get: (t) => (t.change30 === null ? (t.last30 ? 999 : -999) : t.change30) },
};

export function stateTable(summary, states, { sort = 'n', onSort, onPick }) {
  const rows = states.map((s) => ({ s, t: summary.states[s.code]?.totals || { n: 0, s3: 0, k: 0, a: 0, last30: 0, prev30: 0, change30: null } }))
    .sort((a, b) => SORTS[sort].get(b.t) - SORTS[sort].get(a.t) || a.s.name.localeCompare(b.s.name));
  const head = h('tr', {}, h('th', { scope: 'col' }, 'State'),
    Object.entries(SORTS).map(([k, v]) => h('th', { scope: 'col', class: 'num' },
      h('button', { type: 'button', class: `sort${sort === k ? ' on' : ''}`, 'aria-pressed': String(sort === k), onclick: () => onSort(k) }, v.label))));
  const body = rows.map(({ s, t }) => h('tr', { class: 'click', onclick: () => onPick(s.code) },
    h('td', {}, s.code === 'FC' ? 'FCT' : s.name),
    h('td', { class: 'num' }, t.n), h('td', { class: 'num' }, t.s3), h('td', { class: 'num' }, t.k), h('td', { class: 'num' }, t.a),
    h('td', { class: `num ${t.change30 > 0 ? 'up' : t.change30 < 0 ? 'down' : ''}` },
      t.change30 === null ? (t.last30 ? 'new' : '–') : `${t.change30 > 0 ? '+' : ''}${t.change30}%`)));
  return h('div', { class: 'table-wrap' }, h('table', { class: 'states-table' }, h('thead', {}, head), h('tbody', {}, body)));
}
