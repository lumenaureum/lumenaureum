// The LAS vectors (tests/vectors/sealed-v1.json, sealed-v2.json) against the JavaScript library
// (Latens Arca's sealed.js; its folder: LATENS_ARCA_ASSETS, set by tests/conftest.py), in Node 20. Prints one JSON line: {"pass": n, "fail": [names], "purposes": {...}}.
// LAS2 vectors are sealed again byte for byte; LAS1 is read only (nothing seals it any more), so its valid envelopes
// are checked and, in mode 1, opened, and sealing to its P-256 key must be refused (E_KEY).
//   node tests/sealed_vectors.mjs <vectors.json>
//   node tests/sealed_vectors.mjs cross <job.json>    seals and opens what the job lists (for tests/test_sealed_vectors.py)
// The library's randomness is only crypto.getRandomValues (the nonce) and subtle.generateKey (the one-time key): both
// are replaced here, per vector, to reproduce its bytes.
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const here = path.dirname(fileURLToPath(import.meta.url));
const src = fs.readFileSync(path.join(process.env.LATENS_ARCA_ASSETS, "sealed.js"), "utf8");
const LAS = new Function(src + "\nreturn LAS;")();
const core = fs.readFileSync(path.join(here, "sealed_vectors_core.js"), "utf8");
const H = new Function("LAS", "return (" + core + ")(LAS);")(LAS);
const read = f => JSON.parse(fs.readFileSync(f, "utf8"));
const res = process.argv[2] === "cross" ? await H.cross(read(process.argv[3])) : await H.vectors(read(process.argv[2]));
process.stdout.write(JSON.stringify(res) + "\n");
