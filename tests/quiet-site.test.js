// The site asks search engines not to list it, and every page still says who it is and where the data comes from.
const fs = require("fs"), path = require("path"), assert = require("assert");
const read = f => fs.readFileSync(path.join(__dirname, "..", f), "utf8");
for (const f of ["index.html", "privacy.html", "sources.html"]) assert(/<meta name="robots" content="noindex">/.test(read(f)), f + " is hidden from search");
const home = read("index.html"), src = read("sources.html");
assert(/21\+/.test(home) && /Not affiliated/.test(home) && home.includes('./sources.html') && home.includes('./privacy.html'));
for (const s of ["Action Network", "ESPN", "MoneyPuck", "nflverse", "SportsDataverse", "Open-Meteo"]) assert(src.includes(s), s);
assert.strictEqual((src.match(/<main/g) || []).length, 1); assert.strictEqual((src.match(/<\/main>/g) || []).length, 1);
console.log("ok");
