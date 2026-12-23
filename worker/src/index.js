const JSON_HEADERS = { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };
const STATUSES = new Set(["new", "contacted", "qualified", "proposal_sent", "won", "lost", "spam"]);
const json = (body, status = 200, extra = {}) => new Response(JSON.stringify(body), { status, headers: { ...JSON_HEADERS, ...extra } });
const clean = (value, max) => String(value || "").trim().slice(0, max);

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = (env.ALLOWED_ORIGINS || "").split(",").map(v => v.trim()).filter(Boolean);
  if (!origin || !allowed.includes(origin)) return {};
  return {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Methods": "GET, POST, PATCH, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Max-Age": "86400",
    "Vary": "Origin"
  };
}

function authorized(request, env) {
  const supplied = request.headers.get("Authorization") || "";
  return Boolean(env.ADMIN_TOKEN && supplied === "Bearer " + env.ADMIN_TOKEN);
}

async function notifyOwner(lead, env) {
  if (!env.RESEND_API_KEY || !env.NOTIFY_EMAIL) return;
  const text = [
    "A new Global Intelligence enquiry was recorded.",
    "",
    "Lead ID: " + lead.id,
    "Name: " + lead.name,
    "Email: " + lead.email,
    "Company: " + (lead.company || "Not provided"),
    "Research: " + lead.service,
    "Target market: " + lead.region,
    "",
    "Brief:",
    lead.brief,
    "",
    "Source page: " + (lead.page_url || "Not provided")
  ].join("\n");
  try {
    await fetch("https://api.resend.com/emails", {
      method: "POST",
      headers: { "Authorization": "Bearer " + env.RESEND_API_KEY, "Content-Type": "application/json" },
      body: JSON.stringify({
        from: env.EMAIL_FROM || "TrendPulse Intelligence <onboarding@resend.dev>",
        to: [env.NOTIFY_EMAIL],
        subject: "New research enquiry — " + lead.service,
        text
      })
    });
  } catch (_) {
    // The lead is already safely stored; notification failure must not discard it.
  }
}

export default {
  async fetch(request, env) {
    const cors = corsHeaders(request, env);
    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      if (!cors["Access-Control-Allow-Origin"]) return new Response(null, { status: 403 });
      return new Response(null, { status: 204, headers: cors });
    }

    if (url.pathname === "/health" && request.method === "GET") {
      return json({ ok: true, service: "trendpulse-enquiry-api" }, 200, cors);
    }

    if (url.pathname === "/api/leads" && request.method === "POST") {
      if (!cors["Access-Control-Allow-Origin"]) return json({ success: false, error: "Origin not allowed." }, 403);
      const length = Number(request.headers.get("Content-Length") || 0);
      if (length > 12000) return json({ success: false, error: "Request is too large." }, 413, cors);
      let input;
      try { input = await request.json(); } catch (_) { return json({ success: false, error: "Invalid request." }, 400, cors); }
      if (clean(input.website, 200)) return json({ success: true }, 200, cors);
      const lead = {
        name: clean(input.name, 120),
        email: clean(input.email, 254).toLowerCase(),
        company: clean(input.company, 160),
        region: clean(input.region, 120),
        service: clean(input.service, 120),
        brief: clean(input.brief, 4000),
        page_url: clean(input.page_url, 1000),
        referrer: clean(input.referrer, 1000),
        language: clean(input.language, 12) || "en"
      };
      if (!lead.name || !lead.email || !lead.service || !lead.region || !lead.brief ||
          !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(lead.email)) {
        return json({ success: false, error: "Please provide a valid name, business email and complete research brief." }, 422, cors);
      }
      if (!env.DB) return json({ success: false, error: "Enquiry storage is not configured." }, 503, cors);
      const id = crypto.randomUUID();
      try {
        await env.DB.prepare(
          "INSERT INTO leads (id, name, email, company, region, service, brief, page_url, referrer, language, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')"
        ).bind(id, lead.name, lead.email, lead.company, lead.region, lead.service, lead.brief, lead.page_url, lead.referrer, lead.language).run();
        await notifyOwner({ ...lead, id }, env);
        return json({ success: true, id }, 201, cors);
      } catch (_) {
        return json({ success: false, error: "We could not save your enquiry. Please try again." }, 503, cors);
      }
    }

    if (url.pathname === "/api/admin/leads" && request.method === "GET") {
      if (!authorized(request, env)) return json({ error: "Unauthorized." }, 401);
      if (!env.DB) return json({ error: "Enquiry storage is not configured." }, 503);
      const status = clean(url.searchParams.get("status"), 32);
      const limit = Math.min(100, Math.max(1, Number(url.searchParams.get("limit") || 50)));
      const cursor = Math.max(0, Number(url.searchParams.get("offset") || 0));
      const query = status && STATUSES.has(status)
        ? env.DB.prepare("SELECT * FROM leads WHERE status = ? ORDER BY created_at DESC LIMIT ? OFFSET ?").bind(status, limit, cursor)
        : env.DB.prepare("SELECT * FROM leads ORDER BY created_at DESC LIMIT ? OFFSET ?").bind(limit, cursor);
      const rows = await query.all();
      return json({ leads: rows.results || [], limit, offset: cursor });
    }

    const match = url.pathname.match(/^\/api\/admin\/leads\/([0-9a-f-]+)$/i);
    if (match && request.method === "PATCH") {
      if (!authorized(request, env)) return json({ error: "Unauthorized." }, 401);
      if (!env.DB) return json({ error: "Enquiry storage is not configured." }, 503);
      let input;
      try { input = await request.json(); } catch (_) { return json({ error: "Invalid request." }, 400); }
      const status = clean(input.status, 32);
      const notes = clean(input.notes, 3000);
      if (!STATUSES.has(status)) return json({ error: "Unsupported lead status." }, 422);
      const result = await env.DB.prepare("UPDATE leads SET status = ?, notes = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?")
        .bind(status, notes, match[1]).run();
      if (!result.meta || result.meta.changes < 1) return json({ error: "Lead not found." }, 404);
      return json({ success: true, id: match[1], status });
    }

    return json({ error: "Not found." }, 404, cors);
  }
};
