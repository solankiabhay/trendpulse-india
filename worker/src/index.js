const JSON_HEADERS = { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };
const json = (body, status = 200, extra = {}) => new Response(JSON.stringify(body), { status, headers: { ...JSON_HEADERS, ...extra } });
const clean = (value, max) => String(value || "").trim().slice(0, max);

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = (env.ALLOWED_ORIGINS || "").split(",").map(v => v.trim()).filter(Boolean);
  if (!origin || !allowed.includes(origin)) return {};
  return {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    "Vary": "Origin"
  };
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
      return json({ ok: true, service: "trendpulse-enquiry-email" });
    }

    if (url.pathname !== "/api/leads" || request.method !== "POST") {
      return json({ success: false, error: "Not found." }, 404, cors);
    }
    if (!cors["Access-Control-Allow-Origin"]) {
      return json({ success: false, error: "Origin not allowed." }, 403);
    }
    if (!env.RESEND_API_KEY || !env.NOTIFY_EMAIL || !env.EMAIL_FROM) {
      return json({ success: false, error: "Email service is not configured yet." }, 503, cors);
    }

    const length = Number(request.headers.get("Content-Length") || 0);
    if (length > 12000) return json({ success: false, error: "Request is too large." }, 413, cors);

    let input;
    try { input = await request.json(); }
    catch (_) { return json({ success: false, error: "Invalid request." }, 400, cors); }

    if (clean(input.website, 200)) return json({ success: true }, 200, cors);

    const enquiry = {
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
    if (!enquiry.name || !enquiry.email || !enquiry.service || !enquiry.region || !enquiry.brief ||
        !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(enquiry.email)) {
      return json({ success: false, error: "Please provide a valid name, email and complete research brief." }, 422, cors);
    }

    const message = [
      "New Global Intelligence research enquiry",
      "",
      "Name: " + enquiry.name,
      "Email: " + enquiry.email,
      "Company: " + (enquiry.company || "Not provided"),
      "Research type: " + enquiry.service,
      "Target market: " + enquiry.region,
      "",
      "Research brief:",
      enquiry.brief,
      "",
      "Website page: " + (enquiry.page_url || "Not provided"),
      "Referrer: " + (enquiry.referrer || "Not provided"),
      "Language: " + enquiry.language
    ].join("\n");

    try {
      const response = await fetch("https://api.resend.com/emails", {
        method: "POST",
        headers: {
          "Authorization": "Bearer " + env.RESEND_API_KEY,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          from: env.EMAIL_FROM,
          to: [env.NOTIFY_EMAIL],
          reply_to: enquiry.email,
          subject: "New Global Intelligence enquiry — " + enquiry.service,
          text: message
        })
      });
      if (!response.ok) {
        return json({ success: false, error: "Email could not be sent. Please try again or contact us directly." }, 502, cors);
      }
      return json({ success: true, message: "Your enquiry email has been sent." }, 200, cors);
    } catch (_) {
      return json({ success: false, error: "Email service is temporarily unavailable. Please try again." }, 502, cors);
    }
  }
};
