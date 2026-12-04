"use strict";
// The sealed file's own page (docs/sealed-format.md, "Sealed files (LAA)"). Public code: arca.py puts it into every
// sealed file, after the gallery page's styles, with the passphrase block below copied from viewer.html at build time.
// It works offline and never talks to anything: the file's policy allows no connection, and this script makes none.
// Photos are decoded and decrypted one at a time, when shown or saved, and dropped after.
(() => {
// passphrase.js begin
// (replaced at build time by the block of the same name in viewer.html)
// passphrase.js end
const $ = id => document.getElementById(id);
const subtle = window.crypto && window.crypto.subtle;
const te = new TextEncoder();
const ZIP_MAX = 1024 * 1024 * 1024;              // Save all as one zip up to this many bytes of photos; above, one by one
const ROUNDS = 600000;
let head = null, key = null, m = null, cur = -1;

function say(headText, line, error) {
  const to = $(error ? "msgerr" : "msgsay"), other = $(error ? "msgsay" : "msgerr");
  other.textContent = ""; to.textContent = "";
  if (headText) { const b = document.createElement("b"); b.textContent = headText; to.append(b); }
  if (line) { const d = document.createElement("div"); d.textContent = line; to.append(d); }
  $("msgact").textContent = "";
  $("msg").hidden = false;
}
const fail = (headText, line) => say(headText, line, true);

function b64bytes(text) {                        // standard base64 (no line breaks) to bytes
  const t = text.trim();
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(t);
  const s = atob(t), out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}
function b64url(text) { return b64bytes(text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4)); }
const hex = u8 => [...u8].map(b => b.toString(16).padStart(2, "0")).join("");

async function sealedBlock(name) {               // one block's plain bytes: read, decode, decrypt; nothing kept
  const el = $(name);
  if (!el) throw new Error("missing");
  const data = b64bytes(el.textContent);
  return new Uint8Array(await subtle.decrypt({ name: "AES-GCM", iv: data.subarray(0, 12),
    additionalData: te.encode("lumen-aureum-gallery:" + name) }, key, data.subarray(12)));
}
async function photo(i) {                        // photo i's bytes, checked against the manifest's length and SHA-384
  const b = await sealedBlock("laa-" + i);
  const it = m.items[i];
  if (b.length !== it.s || hex(new Uint8Array(await subtle.digest("SHA-384", b))) !== it.sha) throw new Error("damaged");
  return b;
}

function readHead() {
  try {
    const h = JSON.parse($("laa-head").textContent);
    if (h.laa !== 1 || h.kdf !== "pbkdf2-sha512" || h.rounds !== ROUNDS || !/^[A-Za-z0-9_-]{22}$/.test(h.id)
        || !/^[A-Za-z0-9_-]{43}$/.test(h.salt) || !(h.part >= 1 && h.part <= h.parts) || !(h.count >= 1)) return null;
    return h;
  } catch (e) { return null; }
}

async function unlock(word) {
  const salt = b64url(head.salt), id = te.encode(head.id);
  const s = new Uint8Array(salt.length + id.length); s.set(salt); s.set(id, salt.length);
  const base = await subtle.importKey("raw", te.encode(normWord(word)), "PBKDF2", false, ["deriveBits"]);
  const bits = await subtle.deriveBits({ name: "PBKDF2", hash: "SHA-512", salt: s, iterations: head.rounds }, base, 256);
  key = await subtle.importKey("raw", bits, "AES-GCM", false, ["decrypt"]);
  try { return JSON.parse(new TextDecoder().decode(await sealedBlock("laa-m"))); }
  catch (e) { key = null; return null; }
}

function askWord(wrong) {
  return new Promise(resolve => {
    const line = "Type the passphrase from your letter.";
    if (wrong) fail("That passphrase doesn't open this file", line);
    else say("Enter your passphrase", line);
    const f = document.createElement("form"), i = document.createElement("input"), go = document.createElement("button");
    i.type = "password"; i.autocomplete = "off"; i.spellcheck = false; i.id = "word"; i.setAttribute("aria-label", "Passphrase");
    go.type = "submit"; go.textContent = "Open"; go.id = "open";
    f.append(i, go);
    f.onsubmit = e => { e.preventDefault(); if (!i.value.trim()) return; go.disabled = true; say("", "Opening your photos..."); resolve(i.value); };
    $("msgact").append(f);
    i.focus();
  });
}

function safari() {                             // Safari itself (every other browser on a Mac says Safari too)
  const u = navigator.userAgent || "";
  return /Safari\//.test(u) && /Apple/.test(navigator.vendor || "") && !/Chrome|Chromium|CriOS|FxiOS|Edg|OPR|Firefox/.test(u);
}
function fileName(i, used) {                     // a safe, unique name to save photo i under
  let n = String(m.items[i].n || "").replace(/[\\/:*?"<>|\x00-\x1f\x7f​-‏‪-‮⁦-⁩]+/g, "").replace(/^[.\s]+|[.\s]+$/g, "").slice(0, 120);
  if (!n) n = "photo-" + (i + 1);
  if (!/\.jpe?g$/i.test(n)) n += ".jpg";
  if (used) {
    let k = 2, t = n;
    while (used.has(t.toLowerCase())) t = n.replace(/(\.[^.]+)$/, " (" + (k++) + ")$1");
    used.add(t.toLowerCase()); n = t;
  }
  return n;
}
const saved = [];
function saveFile(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name; saved.push(a.href);
  document.body.append(a); a.click(); a.remove();
}
window.addEventListener("pagehide", () => saved.forEach(u => URL.revokeObjectURL(u)));

// A store-only zip, built in pieces (each photo its own Blob, never joined into one buffer here).
const CRC = (() => { const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
  return t; })();
function crc32(b) { let c = 0xffffffff; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
function dosTime(d) {
  return [((d.getHours() << 11) | (d.getMinutes() << 5) | (d.getSeconds() >> 1)) & 0xffff,
    (((d.getFullYear() - 1980) << 9) | ((d.getMonth() + 1) << 5) | d.getDate()) & 0xffff];
}
function zipHead(sig, size, extra) { const b = new Uint8Array(size + extra); const v = new DataView(b.buffer); v.setUint32(0, sig, true); return [b, v]; }
async function saveAll(btn) {
  const n = m.items.length, used = new Set(), label = btn.textContent;
  const total = m.items.reduce((a, it) => a + (+it.s || 0), 0);
  btn.disabled = true;
  try {
    if (total > ZIP_MAX) {                       // too large for one zip in a browser: one photo at a time
      for (let i = 0; i < n; i++) {
        btn.textContent = "Saving photo " + (i + 1) + " of " + n;
        saveFile(new Blob([await photo(i)], { type: "image/jpeg" }), fileName(i, used));
        await new Promise(r => setTimeout(r, 400));
      }
    } else {
      const parts = [], central = [], [tm, dt] = dosTime(new Date());
      let off = 0;
      for (let i = 0; i < n; i++) {
        btn.textContent = "Preparing photo " + (i + 1) + " of " + n;
        const b = await photo(i), name = te.encode(fileName(i, used)), crc = crc32(b);
        const [lh, l] = zipHead(0x04034b50, 30, name.length);
        l.setUint16(4, 20, true); l.setUint16(6, 0x0800, true); l.setUint16(10, tm, true); l.setUint16(12, dt, true);
        l.setUint32(14, crc, true); l.setUint32(18, b.length, true); l.setUint32(22, b.length, true); l.setUint16(26, name.length, true);
        lh.set(name, 30);
        const [ch, c] = zipHead(0x02014b50, 46, name.length);
        c.setUint16(4, 20, true); c.setUint16(6, 20, true); c.setUint16(8, 0x0800, true); c.setUint16(12, tm, true); c.setUint16(14, dt, true);
        c.setUint32(16, crc, true); c.setUint32(20, b.length, true); c.setUint32(24, b.length, true); c.setUint16(28, name.length, true);
        c.setUint32(42, off, true); ch.set(name, 46);
        parts.push(new Blob([lh, b])); central.push(ch);
        off += lh.length + b.length;
      }
      const cd = new Blob(central), [eh, e] = zipHead(0x06054b50, 22, 0);
      e.setUint16(8, n, true); e.setUint16(10, n, true); e.setUint32(12, cd.size, true); e.setUint32(16, off, true);
      const base = head.parts > 1 ? "Photos - part " + head.part + " of " + head.parts : "Photos";
      saveFile(new Blob(parts.concat([cd, eh]), { type: "application/zip" }), base + ".zip");
    }
    btn.textContent = label;
  } catch (e) { btn.textContent = "Something went wrong. Try again"; }
  btn.disabled = false;
}

// Thumbnails are made here, one photo at a time, only for the photos scrolled into view.
const thumbQ = [];
let thumbBusy = false;
async function thumbNext() {
  if (thumbBusy) return;
  thumbBusy = true;
  while (thumbQ.length) {
    const [i, img] = thumbQ.shift();
    try {
      const full = URL.createObjectURL(new Blob([await photo(i)], { type: "image/jpeg" }));
      const im = new Image();
      await new Promise((ok, no) => { im.onload = ok; im.onerror = no; im.src = full; });
      const r = Math.min(1, 480 / Math.max(im.naturalWidth, im.naturalHeight));
      const cv = document.createElement("canvas");
      cv.width = Math.max(1, Math.round(im.naturalWidth * r)); cv.height = Math.max(1, Math.round(im.naturalHeight * r));
      cv.getContext("2d").drawImage(im, 0, 0, cv.width, cv.height);
      URL.revokeObjectURL(full); im.removeAttribute("src");
      const tb = await new Promise(ok => cv.toBlob(ok, "image/jpeg", 0.8));
      cv.width = cv.height = 0;
      if (tb) { img.onload = () => img.classList.add("on"); img.src = URL.createObjectURL(tb); }
    } catch (e) {}
  }
  thumbBusy = false;
}

let big = null, lb = null, opener = null, shown = null, want = -1;
async function show(i) {
  const n = m.items.length;
  cur = (i + n) % n; want = cur;
  if (!lb.classList.contains("open")) { opener = document.activeElement; lb.classList.add("open"); document.body.style.overflow = "hidden"; }
  $("count").textContent = (cur + 1) + " / " + n;
  $("lberr").hidden = true; $("lbload").hidden = false; big.classList.remove("on");
  if (shown) { URL.revokeObjectURL(shown); shown = null; }
  big.removeAttribute("src");
  try {
    const b = await photo(cur);
    if (want !== cur || !lb.classList.contains("open")) return;
    shown = URL.createObjectURL(new Blob([b], { type: "image/jpeg" }));
    big.onload = () => { big.classList.add("on"); $("lbload").hidden = true; };
    big.src = shown;
  } catch (e) {
    if (want !== cur) return;
    $("lbload").hidden = true; $("lberr").hidden = false;
  }
  $("close").focus();
}
function hide() {
  lb.classList.remove("open"); document.body.style.overflow = ""; big.removeAttribute("src"); big.classList.remove("on");
  if (shown) { URL.revokeObjectURL(shown); shown = null; }
  const cell = document.querySelector('.cell[data-i="' + cur + '"]') || opener;
  cur = -1; if (cell && cell.focus) cell.focus();
}

function gallery() {
  $("msg").hidden = true;
  if (m.title) $("title").textContent = m.title;
  const n = m.items.length;
  $("meta").textContent = (head.parts > 1 ? "Part " + head.part + " of " + head.parts + "  ·  " : "") + n + (n === 1 ? " photo" : " photos");
  $("dlall").hidden = false;
  if (safari()) $("safari").hidden = false;     // Safari asks once before it saves anything from a page
  $("dlallb").onclick = () => saveAll($("dlallb"));
  const grid = $("grid");
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    io.unobserve(e.target);
    thumbQ.push([+e.target.dataset.i, e.target.firstChild]); thumbNext();
  }), { rootMargin: "300px 0px" });
  m.items.forEach((it, i) => {
    const c = document.createElement("button");
    c.className = "cell"; c.type = "button"; c.dataset.i = i; c.setAttribute("aria-label", "Photo " + (i + 1));
    const img = document.createElement("img"); img.alt = "";
    const num = document.createElement("span"); num.className = "num"; num.textContent = i + 1;
    c.append(img, num); grid.append(c); io.observe(c);
    c.onclick = () => show(i);
  });
  lb = $("lb"); big = $("big");
  $("prev").onclick = e => { e.stopPropagation(); show(cur - 1); };
  $("next").onclick = e => { e.stopPropagation(); show(cur + 1); };
  $("close").onclick = e => { e.stopPropagation(); hide(); };
  $("lbagain").onclick = e => { e.stopPropagation(); if (cur >= 0) show(cur); };
  lb.onclick = e => { if (e.target === lb) hide(); };
  $("dl").onclick = async e => {
    e.stopPropagation();
    const d = $("dl"), i = cur;
    if (i < 0 || d.disabled) return;
    d.disabled = true;
    try { saveFile(new Blob([await photo(i)], { type: "image/jpeg" }), fileName(i)); d.textContent = "Save this photo"; }
    catch (err) { d.textContent = "Try again"; }
    d.disabled = false;
  };
  document.addEventListener("keydown", e => {
    if (cur < 0) return;
    if (e.key === "ArrowLeft") show(cur - 1);
    else if (e.key === "ArrowRight") show(cur + 1);
    else if (e.key === "Escape") hide();
  });
}

async function start() {
  head = readHead();
  if (head && head.parts > 1) { $("part").textContent = "Part " + head.part + " of " + head.parts; $("part").hidden = false; }
  document.querySelector("header").hidden = false;
  if (!head) { fail("This file can't be opened", "It may be damaged. Contact the studio for a new one."); return; }
  if (!subtle) { fail("This browser can't open this file", "Open it in a current Chrome, Edge, Firefox or Safari on a computer."); return; }
  for (let wrong = false; ; wrong = true) {
    const word = await askWord(wrong);
    let got = null;
    try { got = await unlock(word); } catch (e) { got = null; }
    if (got && Array.isArray(got.items) && got.items.length === head.count && got.part === head.part && got.parts === head.parts) {
      m = got; break;
    }
  }
  gallery();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
