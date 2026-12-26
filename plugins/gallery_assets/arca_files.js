"use strict";
// The page of a sealed file that holds files to save (an Absoluta file, LAA 2; its format is Latens Arca's). Public
// code: arca.py puts it into every such file, after the gallery page's styles, with Latens Arca's passphrase and reader
// blocks put in below. It works offline and never talks to anything: the file's policy allows no connection, and this
// script makes none. It shows nothing it holds: each file is checked, then offered to save, and dropped after.
(() => {
// @READER@
const $ = id => document.getElementById(id);
const subtle = window.crypto && window.crypto.subtle;
let head = null, key = null, m = null, names = [];

function say(headText, line, error) {
  const to = $(error ? "msgerr" : "msgsay"), other = $(error ? "msgsay" : "msgerr");
  other.textContent = ""; to.textContent = "";
  if (headText) { const b = document.createElement("b"); b.textContent = headText; to.append(b); }
  if (line) { const d = document.createElement("div"); d.textContent = line; to.append(d); }
  $("msgact").textContent = "";
  $("msg").hidden = false;
}
const fail = (headText, line) => say(headText, line, true);
const damaged = () => fail("This file can't be opened", "It may be damaged. Ask for a new one.");

const block = name => {                          // one block's sealed bytes; nothing kept
  const el = $(name);
  if (!el) throw new Error("missing");
  return LAA.blockBytes(el.textContent);
};
const item = i => LAA.item(key, head, m, i, block("laa-" + i));    // file i's bytes, checked against the manifest

function readHead() {                            // exactly this format's header, or null
  try { const h = LAA.readHead($("laa-head").textContent); return h.laa === 2 ? h : null; } catch (e) { return null; }
}

function askWord(wrong) {
  return new Promise(resolve => {
    const line = "Type the passphrase for this file.";
    if (wrong) fail("That passphrase doesn't open this file", line);
    else say("Enter the passphrase", line);
    const f = document.createElement("form"), i = document.createElement("input"), go = document.createElement("button");
    i.type = "password"; i.autocomplete = "off"; i.spellcheck = false; i.id = "word"; i.setAttribute("aria-label", "Passphrase");
    go.type = "submit"; go.textContent = "Open"; go.id = "open";
    f.append(i, go);
    f.onsubmit = e => { e.preventDefault(); if (!i.value.trim()) return; go.disabled = true; say("", "Opening your file..."); resolve(i.value); };
    $("msgact").append(f);
    i.focus();
  });
}

function safari() {                             // Safari itself (every other browser on a Mac says Safari too)
  const u = navigator.userAgent || "";
  return /Safari\//.test(u) && /Apple/.test(navigator.vendor || "") && !/Chrome|Chromium|CriOS|FxiOS|Edg|OPR|Firefox/.test(u);
}
function fileName(i, used) {                     // a safe, unique name to save file i under (never a path)
  const it = m.items[i], end = LAA.TYPES[it.t];
  let n = String(it.n || "").replace(/[\\/:*?"<>|\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+/g, "")
    .replace(/^[.\s]+|[.\s]+$/g, "").slice(0, 120);
  if (!n) n = "file-" + (i + 1) + end;
  if (n.toLowerCase().slice(-end.length) !== end) n += end;
  let k = 2, t = n;
  while (used.has(t.toLowerCase())) t = n.slice(0, n.length - end.length) + " (" + (k++) + ")" + end;
  used.add(t.toLowerCase());
  return t;
}
const saved = [];
function saveFile(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name; saved.push(a.href);
  document.body.append(a); a.click(); a.remove();
}
window.addEventListener("pagehide", () => saved.forEach(u => URL.revokeObjectURL(u)));

async function save(i, btn) {
  const label = btn.textContent;
  btn.disabled = true;
  try { saveFile(new Blob([await item(i)], { type: m.items[i].t }), names[i]); btn.textContent = label; }
  catch (e) { btn.textContent = "Can't be opened: the file may be damaged"; }   // N10: said as the photo file says it
  btn.disabled = false;
}

function shown() {
  $("msg").hidden = true;
  if (m.title) $("title").textContent = m.title;
  const n = m.items.length;
  $("meta").textContent = n + (n === 1 ? " file" : " files");
  const used = new Set(), row = $("dlall");
  names = m.items.map((_, i) => fileName(i, used));
  m.items.forEach((_, i) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "save"; b.dataset.i = i; b.textContent = "Save " + names[i];
    b.onclick = () => save(i, b);
    row.append(b);
  });
  row.hidden = false; $("keep").hidden = false;
  if (safari()) $("safari").hidden = false;     // Safari asks once before it saves anything from a page
}

async function start() {
  head = readHead();
  document.querySelector("header").hidden = false;
  if (!head) { damaged(); return; }
  if (!subtle) { fail("This browser can't open this file", "Open it in a current Chrome, Edge, Firefox or Safari on a computer."); return; }
  for (let wrong = false; ; wrong = true) {
    const word = await askWord(wrong);
    try {
      key = await LAA.key(word, head);
      m = await LAA.manifest(key, head, block("laa-m"));
      break;
    } catch (e) {
      if (e.code === "E_MANIFEST") { damaged(); return; }        // it opened, and is not what the format says
    }                                            // the passphrase doesn't open it: ask again
  }
  try { for (let i = 0; i < m.items.length; i++) await item(i); }   // every file checked before any is offered
  catch (e) { m = null; damaged(); return; }
  shown();
}
say("", "Opening your sealed file...");        // until here the page says what is true when no script runs (a phone's preview)
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
