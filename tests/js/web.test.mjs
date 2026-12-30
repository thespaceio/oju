import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { sealJSON, openJSON } from '../../web/js/vault.js';
import { parseVCards, AreaIndex } from '../../web/js/contacts.js';
import { haversineKm, locateState, geometryContains } from '../../web/js/geo.js';

const states = JSON.parse(readFileSync(new URL('../../pipeline/data/states.json', import.meta.url)));
const lgas = JSON.parse(readFileSync(new URL('../../pipeline/data/lgas_source.json', import.meta.url)));
const codeByName = Object.fromEntries(states.map((s) => [s.name, s.code]));
const areas = lgas.map((l) => ({ n: l.name, s: codeByName[l.state] ?? 'FC', lat: l.coordinates.lat, lon: l.coordinates.lng }))
  .concat([{ n: 'Lekki', s: 'LA', lat: 6.45, lon: 3.6, town: true }, { n: 'Wuse', s: 'FC', lat: 9.07, lon: 7.47, town: true }]);

test('vault round trip and wrong passphrase', async () => {
  const box = await sealJSON({ contacts: [{ name: 'Ada', phone: '08030000000' }] }, 'correct horse', 1000);
  assert.equal(box.v, 1);
  assert.ok(!JSON.stringify(box).includes('Ada'), 'plaintext must not appear in the sealed box');
  const out = await openJSON(box, 'correct horse');
  assert.equal(out.contacts[0].name, 'Ada');
  await assert.rejects(openJSON(box, 'wrong horse'), /Wrong passphrase/);
});

test('two seals of the same data differ (random salt and IV)', async () => {
  const a = await sealJSON({ x: 1 }, 'passphrase1', 1000);
  const b = await sealJSON({ x: 1 }, 'passphrase1', 1000);
  assert.notEqual(a.ct, b.ct);
  assert.notEqual(a.salt, b.salt);
});

test('parse vCards from iPhone and Android exports', () => {
  const vcf = [
    'BEGIN:VCARD', 'VERSION:3.0', 'N:Okafor;Chidi;;;', 'FN:Chidi Okafor', 'TEL;type=CELL:+234 803 111 2222',
    'item1.ADR;type=HOME:;;12 Admiralty Way;Lekki;Lagos;;Nigeria', 'END:VCARD',
    'BEGIN:VCARD', 'VERSION:2.1', 'N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Bello;Aisha=C3=A9;;;', 'TEL;CELL:0805 333 4444',
    'TEL;HOME:0805 333 4444', 'NOTE:Works at Wuse market\\, Abuja', 'END:VCARD',
    'BEGIN:VCARD', 'VERSION:3.0', 'FN:No Number', 'END:VCARD',
  ].join('\r\n');
  const cards = parseVCards(vcf);
  assert.equal(cards.length, 3);
  assert.equal(cards[0].name, 'Chidi Okafor');
  assert.deepEqual(cards[0].phones, ['+234 803 111 2222']);
  assert.match(cards[0].address, /Lekki/);
  assert.equal(cards[1].name, 'Aishaé Bello');
  assert.equal(cards[1].phones.length, 1);
  assert.equal(cards[1].note, 'Works at Wuse market, Abuja');
});

test('area guessing', () => {
  const idx = new AreaIndex(areas, states);
  assert.equal(idx.guess('12 Admiralty Way, Lekki, Lagos, Nigeria').n, 'Lekki');
  assert.equal(idx.guess('Ikeja, Lagos').n, 'Ikeja');
  const approx = idx.guess('Somewhere in Kano State');
  assert.equal(approx.s, 'KN');
  assert.equal(idx.guess('London, United Kingdom'), null);
  assert.equal(idx.fromLabel('Wuse, FCT').s, 'FC');
  assert.ok(idx.search('lek').some((a) => a.n === 'Lekki'));
});

test('geometry', () => {
  assert.ok(Math.abs(haversineKm(6.5244, 3.3792, 9.0579, 7.4951) - 530) < 10);
  const sq = { type: 'Polygon', coordinates: [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]], [[0.5, 0.5], [1, 0.5], [1, 1], [0.5, 1], [0.5, 0.5]]] };
  assert.ok(geometryContains(sq, 1.5, 1.5));
  assert.ok(!geometryContains(sq, 0.75, 0.75), 'inside the hole');
  assert.equal(locateState(6.6, 3.35, states, null).code, 'LA');
  assert.equal(locateState(51.5, -0.1, states, null).code, null);
});

test('weekly buckets and change text', async () => {
  globalThis.document = globalThis.document || { createElement: () => ({}) };
  const { weekly, changeText } = await import('../../web/js/trends.js');
  const dates = Array.from({ length: 90 }, (_, i) => `d${i}`);
  const series = { n: Array(90).fill(1), s3: Array(90).fill(0), k: Array(90).fill(2), a: Array(90).fill(0) };
  const w = weekly(series, dates, Array(90).fill('live'));
  assert.equal(w.length, 13);
  assert.equal(w[w.length - 1].n, 7);
  assert.equal(w[0].n, 6); // 90 = 12 full weeks + 6 days
  assert.equal(w.reduce((a, x) => a + x.k, 0), 180);
  assert.match(changeText({ last30: 12, prev30: 8, change30: 50 }), /up 50%/);
  assert.match(changeText({ last30: 0, prev30: 0, change30: null }), /No reported incidents/);
  assert.match(changeText({ last30: 3, prev30: 0, change30: null }), /none in the 30 before/);
});
