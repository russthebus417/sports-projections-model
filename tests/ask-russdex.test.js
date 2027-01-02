"use strict";
require("./fixed-clock");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ask = require("../ask-russdex.js");

const SAMPLE_DATA = {
  dashboard: {
    meta: { date: "2027-01-01", generated_at_et: "2027-01-01 09:30 AM ET" },
    slate: [
      {
        sport: "ncaaf",
        event_id: "401874320",
        start_time_et: "12:00 PM ET",
        note: "Citrus Bowl",
        away: { abbr: "IOWA", short: "Iowa", name: "Iowa Hawkeyes" },
        home: { abbr: "ND", short: "Notre Dame", name: "Notre Dame Fighting Irish" },
        markets: [
          {
            market: "spread",
            consensus: { line: -6.5 },
            model: { line: -8.2 },
            best: [{ side: "ND", line: -6.5, price: -108, book_display: "FanDuel" }]
          },
          {
            market: "moneyline",
            consensus: { fair_prob_a: 0.31, fair_prob_b: 0.69 },
            model: { prob_a: 0.25, prob_b: 0.75 },
            best: [{ side: "ND", price: -230, book_display: "DraftKings" }]
          },
          {
            market: "total",
            consensus: { line: 45.5 },
            model: { line: 43.1 },
            best: [{ side: "Under", line: 45.5, price: -110, book_display: "BetMGM" }]
          }
        ]
      },
      {
        sport: "nba",
        event_id: "401900111",
        start_time_et: "7:00 PM ET",
        away: { abbr: "WAS", short: "Wizards", name: "Washington Wizards" },
        home: { abbr: "ORL", short: "Magic", name: "Orlando Magic" },
        markets: [
          {
            market: "moneyline",
            consensus: { fair_prob_a: 0.28, fair_prob_b: 0.72 },
            model: { prob_a: 0.34, prob_b: 0.66 },
            best: [{ side: "WAS", price: 245, book_display: "BetRivers" }]
          }
        ]
      }
    ],
    recent: [],
    performance: {
      sports: {
        nba: { moneyline: { w: 42, l: 31, units: 6.45 }, spread: { w: 30, l: 24, units: 3.1 } },
        nhl: { moneyline: { w: 28, l: 26, units: 1.2 } }
      }
    }
  },
  props: {
    game_info: {
      "nba:401900111": { matchup: "WAS @ ORL" }
    },
    top: {
      "nba:401900111": [
        {
          player: "Bub Carrington",
          team: "WAS",
          stat: "reb",
          side: "Under",
          line: 2.5,
          price: -130,
          book: "BetRivers",
          proj: 1.85,
          ours: 0.642,
          market: 0.542,
          gap: 0.1,
          official: true
        }
      ]
    },
    games: {
      "nba:401900111": {
        "Bub Carrington": {
          team: "WAS",
          stats: {
            reb: {
              line: 2.5,
              proj: 1.85,
              p_over: 0.358,
              books: [{ book: "BetRivers", over: 105, under: -130 }]
            },
            pts: {
              line: 11.5,
              proj: 12.4,
              p_over: 0.562,
              books: [{ book: "DraftKings", over: -112, under: -108 }]
            }
          }
        }
      }
    }
  },
  propResults: {
    record: {
      since: "2026-11-01",
      w: 103,
      l: 84,
      units: 19.72,
      by_sport: {
        nba: { w: 77, l: 59, units: 18.87 },
        nhl: { w: 26, l: 25, units: 0.85 }
      }
    },
    official_record: {
      nba: { w: 77, l: 64, units: 10.96 },
      nhl: { w: 63, l: 68, units: -5.72 }
    }
  }
};

const BANNED_RE = /\b(papers?|bankrolls?|stakes?|staked|staking)\b/i;

test("sanitizeBannedWords removes paper, bankroll, and stake in any casing or inflection", () => {
  const dirty = "Use a small Stake from your Bankroll and keep a paper trail of stakes and papers.";
  const clean = ask.sanitizeBannedWords(dirty);
  assert.equal(BANNED_RE.test(clean), false, "Banned word leaked: " + clean);
  assert.match(clean, /Units/);
  assert.match(clean, /tracked/i);
});

test("fallback handles team/game matchup with Russdex pick vs book line, edge, and chance", () => {
  const res = ask.answerLocally("What does Russdex like in Iowa vs Notre Dame?", SAMPLE_DATA);
  assert.equal(res.intent, "matchup");
  assert.match(res.answer, /Iowa Hawkeyes @ Notre Dame Fighting Irish/);
  assert.match(res.answer, /Books ND -6.5 vs Russdex ND -8.2/);
  assert.match(res.answer, /75.0%/);
  assert.equal(res.entities.games.length, 1);
  assert.equal(res.entities.games[0].game_id, "ncaaf:401874320");
  assert.equal(res.entities.teams.length, 2);
  assert.equal(BANNED_RE.test(res.answer), false);
});

test("fallback handles player prop lookup with projection, probability, and best book", () => {
  const res = ask.answerLocally("Show me Bub Carrington props tonight", SAMPLE_DATA);
  assert.equal(res.intent, "player_prop");
  assert.match(res.answer, /Bub Carrington/);
  assert.match(res.answer, /rebounds 2.5/);
  assert.match(res.answer, /1.85/);
  assert.match(res.answer, /BetRivers/);
  assert.equal(res.entities.players.length, 1);
  assert.equal(res.entities.players[0].name, "Bub Carrington");
  assert.equal(BANNED_RE.test(res.answer), false);
});

test("fallback handles top props tonight and top plays tonight", () => {
  const propsRes = ask.answerLocally("Top props tonight", SAMPLE_DATA);
  assert.equal(propsRes.intent, "top_props");
  assert.match(propsRes.answer, /Bub Carrington/);
  assert.match(propsRes.answer, /Under 2.5 rebounds/);
  assert.match(propsRes.answer, /\+10\.0% edge/);

  const playsRes = ask.answerLocally("What are the best plays tonight?", SAMPLE_DATA);
  assert.equal(playsRes.intent, "top_plays");
  assert.match(playsRes.answer, /IOWA @ ND/);
  assert.match(playsRes.answer, /ND ML/);
  assert.equal(BANNED_RE.test(playsRes.answer), false);
});

test("fallback handles Russdex record by sport and props market", () => {
  const recAll = ask.answerLocally("What is Russdex record by sport?", SAMPLE_DATA);
  assert.equal(recAll.intent, "record");
  assert.match(recAll.answer, /NBA: moneyline 42-31 \(\+6\.45u\)/);
  assert.match(recAll.answer, /Props overall.*103-84 \(\+19\.72u\)/);

  const recNbaProps = ask.answerLocally("How is Russdex doing on NBA props?", SAMPLE_DATA);
  assert.equal(recNbaProps.intent, "record");
  assert.match(recNbaProps.answer, /NBA 77-59 \(\+18\.87u\)/);
  assert.equal(BANNED_RE.test(recNbaProps.answer), false);
});

test("fallback refuses to invent stats for out-of-scope questions", () => {
  const res = ask.answerLocally("Who won the 1998 World Series MVP?", SAMPLE_DATA);
  assert.equal(res.intent, "out_of_scope");
  assert.match(res.answer, /doesn't cover/i);
  assert.equal(BANNED_RE.test(res.answer), false);
});

test("signed-out users get instant local fallback without calling Edge Function", async () => {
  ask.reset();
  let fetchCalled = 0;
  globalThis.fetch = async () => { fetchCalled++; throw new Error("should not fetch"); };
  globalThis.RussdexAskHost = {
    getData: () => SAMPLE_DATA,
    getSession: () => null
  };
  const msg = await ask.ask("Top props tonight");
  assert.equal(fetchCalled, 0);
  assert.equal(msg.mode, "fallback");
  assert.match(msg.text, /Bub Carrington/);
  assert.match(msg.note, /Sign in for 10 AI answers\/day/);
});

test("signed-in users get mocked Gemini AI answer, banned-word post-filter, and quota update", async () => {
  ask.reset();
  globalThis.RussdexAskHost = {
    getData: () => SAMPLE_DATA,
    getSession: () => ({ access_token: "test-jwt-123" })
  };
  globalThis.fetch = async (url, opts) => {
    assert.match(String(url), /\/functions\/v1\/ask-russdex$/);
    assert.equal(opts.headers.Authorization, "Bearer test-jwt-123");
    return {
      ok: true,
      json: async () => ({
        ok: true,
        mode: "ai",
        model: "gemini-3.5-flash-lite",
        answer: "Russdex projects ND -8.2 vs books -6.5 (75.0% win chance). Keep your bankroll and paper stake small.",
        entities: {
          games: [{ game_id: "ncaaf:401874320", sport: "ncaaf", away_abbr: "IOWA", home_abbr: "ND" }],
          teams: [{ sport: "ncaaf", abbr: "ND", name: "Notre Dame Fighting Irish" }],
          players: []
        },
        quota: { allowed: true, used: 1, limit: 10, remaining: 9, day_et: "2027-01-01" }
      })
    };
  };
  const msg = await ask.ask("Iowa vs Notre Dame");
  assert.equal(msg.mode, "ai");
  assert.equal(msg.model, "gemini-3.5-flash-lite");
  assert.match(msg.text, /ND -8.2/);
  assert.equal(BANNED_RE.test(msg.text), false, "Banned word leaked from AI output: " + msg.text);
  assert.equal(ask.getState().quota.remaining, 9);
});

test("cap-reached and missing-key responses fall back quietly to local answerer", async () => {
  ask.reset();
  globalThis.RussdexAskHost = {
    getData: () => SAMPLE_DATA,
    getSession: () => ({ access_token: "test-jwt-123" })
  };
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({
      ok: false,
      fallback: true,
      reason: "cap_reached",
      quota: { allowed: false, used: 10, limit: 10, remaining: 0, day_et: "2027-01-01", reason: "cap_reached" }
    })
  });
  const capMsg = await ask.ask("Top props tonight");
  assert.equal(capMsg.mode, "fallback");
  assert.equal(capMsg.reason, "cap_reached");
  assert.match(capMsg.note, /Daily AI limit reached \(10\/10 today ET\)/);
  assert.match(capMsg.text, /Bub Carrington/);

  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ ok: false, fallback: true, reason: "no_key" })
  });
  const noKeyMsg = await ask.ask("Russdex record by sport");
  assert.equal(noKeyMsg.mode, "fallback");
  assert.equal(noKeyMsg.reason, "no_key");
  assert.match(noKeyMsg.note, /Giving quick answers/);
});

test("Edge Function, migration SQL, and HTML/manifest wiring follow all repo rules", () => {
  const root = path.join(__dirname, "..");
  const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
  const manifestJson = fs.readFileSync(path.join(root, "manifest.json"), "utf8");
  const edgeIndex = fs.readFileSync(path.join(root, "supabase/functions/ask-russdex/index.ts"), "utf8");
  const edgeCtx = fs.readFileSync(path.join(root, "supabase/functions/ask-russdex/context.ts"), "utf8");
  const migration = fs.readFileSync(path.join(root, "supabase/migrations/20270101_1_ask_russdex_cap.sql"), "utf8");

  assert.match(indexHtml, /id="askBtn"/);
  assert.match(indexHtml, /id="askOverlay"/);
  assert.match(indexHtml, /ask-russdex\.js\?v=r\d+/);
  const versions = new Set([...(indexHtml + manifestJson).matchAll(/\?v=(r\d+)/g)].map((m) => m[1]));
  assert.equal(versions.size, 1, "Cache version mismatch: " + [...versions].join(", "));
  const ver = [...versions][0];
  // scripts/publish.sh writes a month/day timestamp, which restarts each January.
  assert.match(ver, /^r\d+$/, "Cache version must be numeric: " + ver);

  assert.match(edgeIndex, /gemini-3.5-flash-lite/);
  assert.match(edgeIndex, /GEMINI_API_KEY/);
  assert.match(edgeIndex, /x-goog-api-key/);
  assert.match(edgeIndex, /consume_ask_russdex_quota/);
  assert.match(edgeIndex, /refund_ask_russdex_quota/);
  assert.match(edgeIndex, /sanitizeBannedWords/);
  assert.match(edgeCtx, /STRICT DATA LOCK/);
  assert.match(edgeCtx, /Degenerate Sports Club/);

  assert.match(migration, /enable row level security/i);
  assert.match(migration, /revoke all on function public\.consume_ask_russdex_quota\(uuid, integer\) from public, anon, authenticated/i);
  assert.match(migration, /revoke all on function public\.refund_ask_russdex_quota\(uuid, date\) from public, anon, authenticated/i);
  assert.match(migration, /revoke all on function public\.get_ask_russdex_quota\(\) from public, anon/i);
  assert.match(migration, /set search_path to ''/i);
});
