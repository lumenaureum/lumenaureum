(LAS) => {
const subtle = globalThis.crypto.subtle;
const realRandom = globalThis.crypto.getRandomValues.bind(globalThis.crypto);
const realGenerate = subtle.generateKey.bind(subtle);
const hex = h => Uint8Array.from((h || "").match(/../g) || [], x => parseInt(x, 16));
const toHex = u => Array.from(u, b => b.toString(16).padStart(2, "0")).join("");
const b64u = u => btoa(String.fromCharCode.apply(null, Array.from(u))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const sha = async u => toHex(new Uint8Array(await subtle.digest("SHA-256", u)));
const te = new TextEncoder();

function fix(nonceHex, ephPrivHex, ephPubHex) {
  globalThis.crypto.getRandomValues = a => { a.set(hex(nonceHex).subarray(0, a.length)); return a; };
  subtle.generateKey = async () => {
    const p = hex(ephPubHex), c = (p.length - 1) / 2, crv = c === 48 ? "P-384" : "P-256";
    const jwk = { kty: "EC", crv, d: b64u(hex(ephPrivHex)), x: b64u(p.slice(1, 1 + c)), y: b64u(p.slice(1 + c)), ext: true };
    const alg = { name: "ECDH", namedCurve: crv };
    return { privateKey: await subtle.importKey("jwk", jwk, alg, false, ["deriveBits"]),
             publicKey: await subtle.importKey("raw", p, alg, true, []) };
  };
}
function unfix() { globalThis.crypto.getRandomValues = realRandom; subtle.generateKey = realGenerate; }
const code = async f => { try { await f(); return ""; } catch (e) { if (!e.code) throw e; return e.code; } };
const rulePt = n => Uint8Array.from({ length: n }, (_, i) => i % 251);
const ruleEnv = r => { const p = hex(r.prefix_hex), o = new Uint8Array(r.total_len).fill(parseInt(r.fill_byte, 16)); o.set(p); return o; };

async function vectors(V) {
  const K = V.keys;
  let pass = 0; const failed = [];
  const ok = (cond, name) => { if (cond) pass++; else failed.push(name); };
  const purposes = {};
  for (const [k, p] of Object.entries(LAS.PURPOSES)) purposes[k] = { code: p.code, mode: p.mode, max: p.max, kinds: p.kinds };
  ok(Object.keys(V.purposes).every(k => JSON.stringify(purposes[k]) === JSON.stringify(V.purposes[k])), "purposes");
  const seals = V.format === "LAS2";
  for (const v of V.valid) {
    const p = V.purposes[v.purpose], pt = v.plaintext_rule ? rulePt(v.plaintext_rule.len) : hex(v.plaintext_hex);
    const gk = v.link_key ? hex(K[v.link_key]) : null;
    if (!seals) {                                   // LAS1: read only
      if (!v.envelope_hex) continue;
      const env = hex(v.envelope_hex), kid = p.mode === 1 ? null : hex(K.kid_hex);
      ok(await code(() => LAS.check(env, v.purpose, v.gid, kid)) === "", v.name + ":check");
      ok(toHex(await LAS.kidOf(hex(K.recipient_public_hex))) === K.kid_hex, v.name + ":kid");
      if (p.mode === 1) ok(toHex(await LAS.openLink(v.purpose, v.gid, gk, env)) === toHex(pt), v.name + ":open");
      else ok(await code(() => LAS.sealStudio(v.purpose, hex(K.recipient_public_hex), pt,
        p.mode === 3 ? { gid: v.gid, linkKey: gk } : undefined)) === "E_KEY", v.name + ":no-las1-seal");
      continue;
    }
    fix(v.nonce_hex, K.eph_private_hex, K.eph_public_hex);
    let env;
    try {
      env = p.mode === 1 ? await LAS.sealLink(v.purpose, v.gid, gk, pt)
        : await LAS.sealStudio(v.purpose, hex(K[v.recipient + "_public_hex"]), pt, p.mode === 3 ? { gid: v.gid, linkKey: gk } : undefined);
    } finally { unfix(); }
    if (v.envelope_hex) ok(toHex(env) === v.envelope_hex && LAS.encode(env) === v.envelope_b64u, v.name + ":seal");
    else ok(env.length === v.envelope_len && await sha(env) === v.envelope_sha256, v.name + ":seal");
    const kid = p.mode === 1 ? null : hex(K.kid_hex);
    ok(await code(() => LAS.check(env, v.purpose, v.gid, kid)) === "", v.name + ":check");
    ok(toHex(await LAS.kidOf(hex(K.recipient_public_hex))) === K.kid_hex, v.name + ":kid");
    if (p.mode === 1) ok(toHex(await LAS.openLink(v.purpose, v.gid, gk, env)) === toHex(pt), v.name + ":open");
  }
  for (const v of V.invalid) {
    if (!seals && v.name === "version-LAS2") continue;
    const env = v.envelope_rule ? ruleEnv(v.envelope_rule) : hex(v.envelope_hex), x = v.expect;
    ok(await code(() => LAS.check(env, x.purpose, x.gid, x.kid_hex ? hex(x.kid_hex) : null)) === v.check, v.name + ":check");
    if (V.purposes[x.purpose].mode === 1)
      ok(await code(() => LAS.openLink(x.purpose, x.gid, hex(K[x.link_key]), env)) === v.open, v.name + ":open");
  }
  for (const t of V.transport) {
    const d = t.d_rule ? t.d_rule.char.repeat(t.d_rule.len) : t.d;
    let got = "", out = null;
    try { out = LAS.decode(d, t.purpose); } catch (e) { if (!e.code) throw e; got = e.code; }
    let same = got === t.error;
    if (same && !got) same = t.bytes_hex !== undefined ? toHex(out) === t.bytes_hex : out.length === t.bytes_len && await sha(out) === t.bytes_sha256;
    ok(same, t.name);
  }
  return { pass, fail: failed, purposes };
}

async function cross(J) {
  const out = { sealed: [], opened: [] };
  for (const s of J.seal || []) {
    const p = LAS.PURPOSES[s.purpose], gk = s.link_key_hex ? hex(s.link_key_hex) : null;
    const env = p.mode === 1 ? await LAS.sealLink(s.purpose, s.gid, gk, hex(s.plaintext_hex))
      : await LAS.sealStudio(s.purpose, hex(s.recipient_public_hex), hex(s.plaintext_hex), p.mode === 3 ? { gid: s.gid, linkKey: gk } : undefined);
    out.sealed.push(toHex(env));
  }
  out.refused = [];
  for (const s of J.refuse || []) {
    const p = LAS.PURPOSES[s.purpose], gk = s.link_key_hex ? hex(s.link_key_hex) : null;
    out.refused.push(await code(() => LAS.sealStudio(s.purpose, hex(s.recipient_public_hex), hex(s.plaintext_hex),
      p.mode === 3 ? { gid: s.gid, linkKey: gk } : undefined)));
  }
  for (const o of J.open || []) {
    try { out.opened.push(toHex(await LAS.openLink(o.purpose, o.gid, hex(o.link_key_hex), hex(o.envelope_hex)))); }
    catch (e) { out.opened.push(e.code || "error"); }
  }
  return out;
}

  return { vectors, cross };
}

