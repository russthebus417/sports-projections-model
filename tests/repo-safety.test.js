"use strict";
// Everything in this repository is public. These checks catch the mistakes that have broken the site, and the ones that would leak a key.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const root = path.join(__dirname, "..");
const files = execFileSync("git", ["ls-files", "-z"], { cwd: root, encoding: "utf8", maxBuffer: 1 << 26 }).split("\0")
  .filter((f) => /\.(js|ts|html|css|json|ya?ml|py|md|sql|toml|sh|txt)$|(^|\/)\.env/.test(f) && fs.existsSync(path.join(root, f)) && fs.statSync(path.join(root, f)).size < 5e6);
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");

// A Supabase service key skips every access rule. The public (anon or publishable) key is meant to be in the site.
function secretIn(text) {
  if (/sb_secret_[A-Za-z0-9_-]{10,}/.test(text)) return "a Supabase secret key";
  if (/postgres(ql)?:\/\/[^\s:"'\[<]+:[^\s@"'\[<]{6,}@[^\s"']*supabase/.test(text)) return "a database password";
  for (const m of text.matchAll(/eyJ[A-Za-z0-9_-]{10,}\.(eyJ[A-Za-z0-9_-]{10,})\.[A-Za-z0-9_-]{10,}/g)) {
    try { if (JSON.parse(Buffer.from(m[1], "base64url").toString()).role === "service_role") return "a Supabase service_role key"; } catch (e) { /* not a key */ }
  }
  return "";
}

test("No unfinished merges", () => {
  assert.deepEqual(files.filter((f) => /^(<<<<<<< |>>>>>>> )/m.test(read(f))), []);
});

test("No private keys in public files", () => {
  assert.deepEqual(files.map((f) => [f, secretIn(read(f))]).filter((x) => x[1]).map((x) => x.join(": ")), []);
});

test("The key check knows a private key from a public one", () => {
  const jwt = (role) => ["eyJhbGciOiJIUzI1NiJ9", Buffer.from(JSON.stringify({ iss: "x", role })).toString("base64url"), "c2lnbmF0dXJlLXRlc3Q"].join(".");
  assert.match(secretIn(jwt("service_role")), /service_role/);
  assert.equal(secretIn(jwt("anon")), "");
  assert.match(secretIn("sb_" + "secret_abcdefghijklmnop"), /secret key/);
});
