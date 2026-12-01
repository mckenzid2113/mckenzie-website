// McKenzie Consulting booking helper (Cloudflare Worker).
// Keeps the Calendly key private and lets the website's own calendar
// show real open times and book them in one step.
// Needs one secret named CALENDLY_TOKEN (a Calendly personal access token).

const ALLOWED = ["https://mckenzieconsulting.net", "https://www.mckenzieconsulting.net"];
const SLUG = "30min"; // end of the Calendly event link
let eventTypeCache = null; // refreshed every 5 minutes so Calendly setting changes show up

function cors(req) {
  const o = req.headers.get("Origin") || "";
  return {
    "Access-Control-Allow-Origin": ALLOWED.includes(o) ? o : ALLOWED[0],
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Vary": "Origin",
  };
}
function json(req, body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...cors(req) } });
}
async function calendly(env, path, init = {}) {
  const r = await fetch("https://api.calendly.com" + path, {
    ...init,
    headers: { Authorization: "Bearer " + env.CALENDLY_TOKEN, "Content-Type": "application/json" },
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.message || "Calendly error " + r.status); e.status = r.status; throw e; }
  return j;
}
async function eventType(env) {
  if (eventTypeCache && Date.now() - eventTypeCache.at < 5 * 60 * 1000) return eventTypeCache.et;
  const me = await calendly(env, "/users/me");
  const list = await calendly(env, "/event_types?active=true&count=100&user=" + encodeURIComponent(me.resource.uri));
  const et = list.collection.find((e) => (e.scheduling_url || "").endsWith("/" + SLUG)) || list.collection[0];
  if (!et) throw new Error("No active Calendly event found");
  eventTypeCache = { et, at: Date.now() };
  return et;
}

async function slots(req, env, url) {
  const m = /^(\d{4})-(\d{2})$/.exec(url.searchParams.get("month") || "");
  if (!m) return json(req, { error: "month=YYYY-MM required" }, 400);
  const et = await eventType(env);
  const first = new Date(Date.UTC(+m[1], +m[2] - 1, 1, 8)); // ~midnight Pacific
  const next = new Date(Date.UTC(+m[1], +m[2], 1, 8));
  const start = new Date(Math.max(first.getTime(), Date.now() + 5 * 60 * 1000));
  if (next <= start) return json(req, { slots: [] });
  // Calendly limits each request to a short window, so ask one week at a time.
  const windows = [];
  for (let a = start.getTime(); a < next.getTime(); a += 7 * 864e5) {
    windows.push([new Date(a), new Date(Math.min(a + 7 * 864e5 - 1000, next.getTime()))]);
  }
  const parts = await Promise.all(windows.map(([a, b]) =>
    calendly(env, "/event_type_available_times?event_type=" + encodeURIComponent(et.uri) + "&start_time=" + a.toISOString() + "&end_time=" + b.toISOString())));
  const slots = [];
  parts.forEach((r) => r.collection.forEach((s) => { if (s.status === "available") slots.push(s.start_time); }));
  return json(req, { slots });
}

async function book(req, env) {
  const b = await req.json().catch(() => null);
  if (!b || !b.name || !b.email || !b.start_time) return json(req, { error: "Name, email and time are required." }, 400);
  const et = await eventType(env);
  const answers = [b.company, b.topic, b.message].map((x) => String(x || "").slice(0, 2000).trim());
  const qs = (et.custom_questions || []).filter((q) => q.enabled !== false).sort((a, c) => a.position - c.position);
  const qa = [];
  qs.forEach((q, i) => { if (i < 3 && answers[i]) qa.push({ question: q.name, answer: answers[i], position: q.position }); });
  // Use the video location set on the Calendly event (Google Meet, Zoom, Teams...).
  const locs = et.locations || [];
  const loc = locs.find((l) => /conference$/.test(l.kind));
  const body = {
    event_type: et.uri,
    start_time: b.start_time,
    invitee: { name: String(b.name).slice(0, 200), email: String(b.email).slice(0, 200), timezone: b.timezone || "America/Los_Angeles" },
    questions_and_answers: qa,
  };
  if (loc) body.location = { kind: loc.kind };
  let r;
  try {
    r = await calendly(env, "/invitees", { method: "POST", body: JSON.stringify(body) });
  } catch (e) {
    // If Calendly wants a location we didn't send, fall back to Google Meet.
    if (body.location || !/location/i.test(e.message)) throw e;
    body.location = { kind: "google_conference" };
    r = await calendly(env, "/invitees", { method: "POST", body: JSON.stringify(body) });
  }
  return json(req, { ok: true, cancel_url: r.resource && r.resource.cancel_url, reschedule_url: r.resource && r.resource.reschedule_url });
}

export default {
  async fetch(req, env) {
    if (req.method === "OPTIONS") return new Response(null, { headers: cors(req) });
    const url = new URL(req.url);
    try {
      if (req.method === "GET" && url.pathname === "/slots") return await slots(req, env, url);
      if (req.method === "POST" && url.pathname === "/book") return await book(req, env);
      return json(req, { error: "Not found" }, 404);
    } catch (e) {
      return json(req, { error: e.message }, e.status && e.status < 500 ? e.status : 502);
    }
  },
};
