// The private contacts vault. Contacts are encrypted on this device with a key
// derived from a passphrase (PBKDF2-SHA256, 310,000 rounds) and AES-GCM. The
// passphrase and the plain list exist only in memory while unlocked. Nothing
// here talks to the network.

const STORE_KEY = 'oju.vault.v1';
const ITERATIONS = 310000;
const enc = new TextEncoder();
const dec = new TextDecoder();

const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

async function deriveKey(passphrase, salt, iterations = ITERATIONS) {
  const base = await crypto.subtle.importKey('raw', enc.encode(passphrase), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', salt, iterations },
    base,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt'],
  );
}

export async function sealJSON(value, passphrase, iterations = ITERATIONS) {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await deriveKey(passphrase, salt, iterations);
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, enc.encode(JSON.stringify(value)));
  return { v: 1, kdf: 'PBKDF2-SHA256', iterations, salt: b64(salt), iv: b64(iv), ct: b64(ct) };
}

export async function openJSON(box, passphrase) {
  if (!box || box.v !== 1) throw new Error('Unknown vault format');
  const key = await deriveKey(passphrase, unb64(box.salt), box.iterations || ITERATIONS);
  try {
    const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: unb64(box.iv) }, key, unb64(box.ct));
    return JSON.parse(dec.decode(pt));
  } catch {
    throw new Error('Wrong passphrase');
  }
}

function readStore() {
  try { return JSON.parse(localStorage.getItem(STORE_KEY) || 'null'); } catch { return null; }
}

function writeStore(box) {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(box)); return true; } catch { return false; }
}

export class Vault {
  constructor() {
    this.contacts = null; // null means locked
    this.passphrase = null;
    this.timer = null;
    this.listeners = new Set();
    this.idleMs = 10 * 60 * 1000;
  }

  get exists() { return !!readStore(); }
  get unlocked() { return Array.isArray(this.contacts); }

  onChange(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); }
  emit() { for (const fn of this.listeners) fn(this); }

  touch() {
    clearTimeout(this.timer);
    if (this.unlocked) this.timer = setTimeout(() => this.lock(), this.idleMs);
  }

  async create(passphrase) {
    if (!passphrase || passphrase.length < 8) throw new Error('Use at least 8 characters');
    this.contacts = [];
    this.passphrase = passphrase;
    await this.save();
    this.touch();
    this.emit();
  }

  async unlock(passphrase) {
    const box = readStore();
    this.contacts = (await openJSON(box, passphrase)).contacts || [];
    this.passphrase = passphrase;
    this.touch();
    this.emit();
  }

  lock() {
    this.contacts = null;
    this.passphrase = null;
    clearTimeout(this.timer);
    this.emit();
  }

  async save() {
    if (!this.unlocked) throw new Error('Vault is locked');
    const box = await sealJSON({ contacts: this.contacts }, this.passphrase);
    if (!writeStore(box)) throw new Error('This browser would not save the vault (storage full or blocked)');
    this.touch();
  }

  async upsert(contact) {
    const c = { ...contact, id: contact.id || crypto.randomUUID(), updated: new Date().toISOString() };
    const i = this.contacts.findIndex((x) => x.id === c.id);
    if (i >= 0) this.contacts[i] = c; else this.contacts.push(c);
    await this.save();
    this.emit();
    return c;
  }

  async addMany(list) {
    for (const c of list) this.contacts.push({ ...c, id: crypto.randomUUID(), updated: new Date().toISOString() });
    await this.save();
    this.emit();
  }

  async remove(id) {
    this.contacts = this.contacts.filter((c) => c.id !== id);
    await this.save();
    this.emit();
  }

  async changePassphrase(next) {
    if (!next || next.length < 8) throw new Error('Use at least 8 characters');
    this.passphrase = next;
    await this.save();
  }

  async exportBackup() {
    if (!this.unlocked) throw new Error('Vault is locked');
    return sealJSON({ contacts: this.contacts, exported: new Date().toISOString(), app: 'oju' }, this.passphrase);
  }

  async importBackup(box, passphrase) {
    const data = await openJSON(box, passphrase);
    const known = new Set(this.contacts.map((c) => `${c.name}|${c.phone}`));
    const fresh = (data.contacts || []).filter((c) => !known.has(`${c.name}|${c.phone}`));
    await this.addMany(fresh.map(({ id, ...rest }) => rest));
    return fresh.length;
  }

  wipe() {
    try { localStorage.removeItem(STORE_KEY); } catch { /* ignore */ }
    this.lock();
  }
}
