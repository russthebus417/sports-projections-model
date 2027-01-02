// Supabase Edge Function: ask-russdex
// Answers questions about Degenerate Sports Club / Russdex games, props, and records
// using Google's Gemini free-tier API, strictly locked to Russdex data.
// Enforces a per-user daily cap server-side via Supabase Postgres RPCs.

import { createClient } from "https://esm.sh/@supabase/supabase-js@2.49.1";
import { buildContext, sanitizeBannedWords, SYSTEM_PROMPT, type CommunityGameAgg, type RussdexDataBundle } from "./context.ts";

const DATA_BASE = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data";
const DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite";
const DEFAULT_DAILY_CAP = 10;
const CACHE_TTL_MS = 180_000; // 3 minutes per isolate

const ALLOWED_ORIGINS = new Set([
  "https://russthebus417.github.io",
  "http://localhost:8000",
  "http://127.0.0.1:8000",
  "http://localhost:3000",
  "http://127.0.0.1:3000"
]);

function corsHeaders(req: Request): Record<string, string> {
  const origin = req.headers.get("origin") || "";
  const allow = ALLOWED_ORIGINS.has(origin) || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin)
    ? origin
    : "https://russthebus417.github.io";
  return {
    "Access-Control-Allow-Origin": allow,
    "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Vary": "Origin"
  };
}

function jsonResp(req: Request, body: Record<string, unknown>, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...corsHeaders(req) }
  });
}

let cachedBundle: { at: number; data: RussdexDataBundle } | null = null;

async function fetchJson(url: string): Promise<any | null> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    const res = await fetch(url, { signal: controller.signal });
    clearTimeout(timer);
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

async function loadRussdexData(): Promise<RussdexDataBundle> {
  if (cachedBundle && Date.now() - cachedBundle.at < CACHE_TTL_MS) {
    return cachedBundle.data;
  }
  const [dashboard, props, propResults, forecastTracker, priceWatch] = await Promise.all([
    fetchJson(`${DATA_BASE}/dashboard.json`),
    fetchJson(`${DATA_BASE}/props.json`),
    fetchJson(`${DATA_BASE}/prop_results.json`),
    fetchJson(`${DATA_BASE}/forecast_tracker.json`),
    fetchJson(`${DATA_BASE}/price_watch.json`)
  ]);
  const data: RussdexDataBundle = { dashboard, props, propResults, forecastTracker, priceWatch };
  if (dashboard) cachedBundle = { at: Date.now(), data };
  return data;
}

async function loadCommunityAggregates(admin: any, gameIds: string[]): Promise<CommunityGameAgg[]> {
  if (!gameIds.length) return [];
  try {
    const [{ data: picks }, { data: legs }] = await Promise.all([
      admin.from("picks").select("game_id,market,side,units").in("game_id", gameIds).limit(400),
      admin.from("parlay_legs").select("game_id").in("game_id", gameIds).limit(400)
    ]);
    const byGame = new Map<string, { picks: number; parlay_legs: number; sides: Map<string, { market: string; side: string; picks: number; units: number }> }>();
    for (const gid of gameIds) byGame.set(gid, { picks: 0, parlay_legs: 0, sides: new Map() });
    for (const p of picks || []) {
      const g = byGame.get(p.game_id);
      if (!g) continue;
      g.picks += 1;
      const sk = `${p.market}|${p.side}`;
      const cur = g.sides.get(sk) || { market: p.market, side: p.side, picks: 0, units: 0 };
      cur.picks += 1;
      cur.units += Number(p.units) || 0;
      g.sides.set(sk, cur);
    }
    for (const l of legs || []) {
      const g = byGame.get(l.game_id);
      if (g) g.parlay_legs += 1;
    }
    return [...byGame.entries()]
      .filter(([, v]) => v.picks > 0 || v.parlay_legs > 0)
      .map(([game_id, v]) => ({
        game_id,
        picks: v.picks,
        parlay_legs: v.parlay_legs,
        top_sides: [...v.sides.values()].sort((a, b) => b.picks - a.picks).slice(0, 4)
      }));
  } catch {
    return [];
  }
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders(req) });
  }
  if (req.method !== "POST") {
    return jsonResp(req, { ok: false, fallback: true, reason: "method_not_allowed" }, 405);
  }

  let body: any = null;
  try {
    body = await req.json();
  } catch {
    return jsonResp(req, { ok: false, fallback: true, reason: "invalid_json" }, 400);
  }

  const question = String(body?.question || "").trim().replace(/\s+/g, " ");
  if (question.length < 2 || question.length > 300) {
    return jsonResp(req, { ok: false, fallback: true, reason: "invalid_question" }, 400);
  }

  const geminiKey = Deno.env.get("GEMINI_API_KEY") || "";
  if (!geminiKey) {
    return jsonResp(req, { ok: false, fallback: true, reason: "no_key" }, 200);
  }

  const supabaseUrl = Deno.env.get("SUPABASE_URL") || "";
  const anonKey = Deno.env.get("SUPABASE_ANON_KEY") || "";
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "";
  if (!supabaseUrl || !anonKey || !serviceKey) {
    return jsonResp(req, { ok: false, fallback: true, reason: "server_config" }, 200);
  }

  const authHeader = req.headers.get("authorization") || "";
  const jwt = authHeader.replace(/^Bearer\s+/i, "").trim();
  if (!jwt) {
    return jsonResp(req, { ok: false, fallback: true, reason: "auth_required" }, 200);
  }

  const userClient = createClient(supabaseUrl, anonKey, {
    auth: { persistSession: false, autoRefreshToken: false }
  });
  const { data: userData, error: authErr } = await userClient.auth.getUser(jwt);
  if (authErr || !userData?.user?.id) {
    return jsonResp(req, { ok: false, fallback: true, reason: "auth_required" }, 200);
  }
  const userId = userData.user.id;

  const dailyCap = Math.max(1, Math.min(Number(Deno.env.get("ASK_RUSSDEX_DAILY_CAP")) || DEFAULT_DAILY_CAP, 100));
  const adminClient = createClient(supabaseUrl, serviceKey, {
    auth: { persistSession: false, autoRefreshToken: false }
  });

  // Atomically reserve 1 daily question for this user.
  const { data: quota, error: quotaErr } = await adminClient.rpc("consume_ask_russdex_quota", {
    p_user_id: userId,
    p_limit: dailyCap
  });
  if (quotaErr || !quota) {
    return jsonResp(req, { ok: false, fallback: true, reason: "quota_error" }, 200);
  }
  if (!quota.allowed) {
    return jsonResp(req, {
      ok: false,
      fallback: true,
      reason: quota.reason || "cap_reached",
      quota
    }, 200);
  }

  const refund = async () => {
    try {
      await adminClient.rpc("refund_ask_russdex_quota", { p_user_id: userId, p_day_et: quota.day_et });
    } catch { /* best-effort refund */ }
  };

  try {
    const bundle = await loadRussdexData();
    const initial = buildContext(question, bundle);
    const community = await loadCommunityAggregates(adminClient, initial.matchedGameIds);
    const { context, entities } = community.length
      ? buildContext(question, { ...bundle, community })
      : initial;

    const model = (Deno.env.get("GEMINI_MODEL") || DEFAULT_GEMINI_MODEL).trim();
    const endpoint = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`;

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 14_000);
    const gemRes = await fetch(endpoint, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": geminiKey
      },
      body: JSON.stringify({
        system_instruction: { parts: [{ text: SYSTEM_PROMPT }] },
        contents: [{
          role: "user",
          parts: [{
            text: `RUSSDEX CONTEXT:\n${context || "(No matching records found in current snapshot.)"}\n\nUSER QUESTION: ${question}`
          }]
        }],
        generationConfig: {
          temperature: 0.2,
          maxOutputTokens: 360
        }
      })
    });
    clearTimeout(timer);

    if (gemRes.status === 429) {
      await refund();
      return jsonResp(req, { ok: false, fallback: true, reason: "quota_exhausted" }, 200);
    }
    if (!gemRes.ok) {
      await refund();
      return jsonResp(req, { ok: false, fallback: true, reason: "upstream_error" }, 200);
    }

    const payload = await gemRes.json();
    const rawText = (payload?.candidates?.[0]?.content?.parts || [])
      .map((p: any) => (typeof p?.text === "string" ? p.text : ""))
      .join("")
      .trim();

    if (!rawText) {
      await refund();
      return jsonResp(req, { ok: false, fallback: true, reason: "empty_response" }, 200);
    }

    const answer = sanitizeBannedWords(rawText);
    return jsonResp(req, {
      ok: true,
      mode: "ai",
      model,
      answer,
      entities,
      quota
    }, 200);
  } catch {
    await refund();
    return jsonResp(req, { ok: false, fallback: true, reason: "upstream_error" }, 200);
  }
});
