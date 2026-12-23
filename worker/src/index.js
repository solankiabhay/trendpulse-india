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


const ADMIN_HTML = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TrendPulse | Private Enquiry Desk</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#071321;color:#edf4fc;font:15px system-ui,sans-serif}
main{max-width:1180px;margin:36px auto;padding:0 18px}h1{font-size:clamp(1.8rem,4vw,2.7rem);margin:0 0 8px}
p{color:#a8b8ca}.panel{padding:20px;border:1px solid #29425d;border-radius:12px;background:#0b1b2d;margin:20px 0}
input,select,textarea,button{font:inherit;border-radius:7px;padding:10px;border:1px solid #34506b;background:#10243a;color:#edf4fc}
button{background:#d9bb78;color:#101a27;font-weight:700;cursor:pointer;border:0}
.toolbar{display:flex;gap:10px;flex-wrap:wrap}.toolbar input{min-width:260px;flex:1}
#status{color:#e6c47a}.lead{border-top:1px solid #29425d;padding:16px 0;display:grid;grid-template-columns:1.1fr 1fr 1fr 1fr;gap:12px}
small{display:block;color:#90a5bd;margin-top:4px}.lead strong{color:#e6c47a}.lead textarea{width:100%;min-height:64px}
@media(max-width:760px){.lead{grid-template-columns:1fr 1fr}}@media(max-width:480px){.lead{grid-template-columns:1fr}}
</style></head><body><main>
<h1>Private Enquiry Desk</h1><p>Review incoming Global Intelligence research enquiries and track each lead through your sales pipeline.</p>
<section class="panel"><div class="toolbar"><input id="token" type="password" autocomplete="off" placeholder="Admin access token" aria-label="Admin access token">
<select id="filter"><option value="">All enquiries</option><option>new</option><option>contacted</option><option>qualified</option><option>proposal_sent</option><option>won</option><option>lost</option><option>spam</option></select><button id="load">Load enquiries</button></div><p id="status" role="status">Enter your admin token to view leads. The token is kept in this page's memory only.</p></section>
<section class="panel"><div id="leads"></div></section>
</main><script>
(() => {
 const token=document.getElementById("token"), filter=document.getElementById("filter"), status=document.getElementById("status"), list=document.getElementById("leads");
 const states=["new","contacted","qualified","proposal_sent","won","lost","spam"];
 const node=(tag,value)=>{const el=document.createElement(tag);if(value!==undefined)el.textContent=value;return el;};
 async function request(path,options={}){const r=await fetch(path,{...options,headers:{"Authorization":"Bearer "+token.value,"Content-Type":"application/json",...(options.headers||{})}});const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||"Request failed");return d;}
 async function load(){if(!token.value.trim()){status.textContent="Enter the admin token first.";return;}status.textContent="Loading enquiries…";list.replaceChildren();try{const q=filter.value?"?status="+encodeURIComponent(filter.value):"";const d=await request("/api/admin/leads"+q);status.textContent=(d.leads||[]).length+" enquiries loaded.";for(const lead of d.leads||[]){const card=node("article");card.className="lead";const details=node("div");details.append(node("strong",lead.name),node("small",lead.email),node("small",lead.company||"Company not provided"),node("small",new Date(lead.created_at+"Z").toLocaleString()));const brief=node("div");brief.append(node("b",lead.service+" · "+lead.region),node("p",lead.brief),node("small","Source: "+(lead.page_url||"Not recorded")));const controls=node("div");const select=node("select");states.forEach(s=>{const o=node("option",s);o.value=s;select.append(o);});select.value=lead.status;const notes=node("textarea");notes.placeholder="Internal follow-up notes";notes.value=lead.notes||"";const save=node("button","Save status & notes");save.addEventListener("click",async()=>{save.disabled=true;try{await request("/api/admin/leads/"+lead.id,{method:"PATCH",body:JSON.stringify({status:select.value,notes:notes.value})});status.textContent="Lead updated."; }catch(e){status.textContent=e.message;}finally{save.disabled=false;}});controls.append(select,notes,save);card.append(details,brief,controls);list.append(card);}}catch(e){status.textContent=e.message;}}
 document.getElementById("load").addEventListener("click",load);filter.addEventListener("change",load);
})();
</script></body></html>`;

export default {
  async fetch(request, env) {
    const cors = corsHeaders(request, env);
    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      if (!cors["Access-Control-Allow-Origin"]) return new Response(null, { status: 403 });
      return new Response(null, { status: 204, headers: cors });
    }

    if (url.pathname === "/admin" && request.method === "GET") {\n      return new Response(ADMIN_HTML, { headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" } });\n    }\n\n    if (url.pathname === "/health" && request.method === "GET") {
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
