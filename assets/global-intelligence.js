(() => {
  "use strict";
  const form = document.getElementById("gi-request-form");
  if (!form) return;
  const root = form.closest(".global-intelligence");
  const status = document.getElementById("gi-form-status");
  const button = form.querySelector('button[type="submit"]');
  const endpoint = (root && root.dataset.leadEndpoint || "").trim();
  const setStatus = (message, state) => {
    if (!status) return;
    status.textContent = message;
    status.dataset.state = state || "info";
  };
  const originalLabel = button ? button.textContent.trim() : "";
  let submitting = false;
  const setBusy = (busy) => {
    if (!button) return;
    button.disabled = busy;
    button.setAttribute("aria-busy", String(busy));
    button.textContent = busy ? "Sending enquiry…" : originalLabel;
  };

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (submitting || !form.reportValidity()) return;
    const values = new FormData(form);
    if (String(values.get("website") || "").trim()) return;
    if (!endpoint) {
      setStatus("The enquiry service is not connected yet. Please contact us directly.", "warning");
      return;
    }

    const payload = {
      name: String(values.get("name") || "").trim(),
      email: String(values.get("email") || "").trim(),
      company: String(values.get("company") || "").trim(),
      region: String(values.get("region") || "").trim(),
      service: String(values.get("service") || "").trim(),
      brief: String(values.get("brief") || "").trim(),
      page_url: window.location.href,
      referrer: document.referrer || "",
      language: document.documentElement.lang || "en",
      website: ""
    };

    submitting = true;
    setBusy(true);
    setStatus("Sending your enquiry…", "info");

    const frame = document.createElement("iframe");
    const targetName = "gi-enquiry-" + Date.now();
    frame.name = targetName;
    frame.title = "Enquiry submission";
    frame.hidden = true;
    const postForm = document.createElement("form");
    postForm.method = "POST";
    postForm.action = endpoint;
    postForm.target = targetName;
    postForm.acceptCharset = "UTF-8";
    postForm.hidden = true;

    Object.entries(payload).forEach(([name, value]) => {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      postForm.appendChild(input);
    });

    let settled = false;
    const finish = (ok, message) => {
      if (settled) return;
      settled = true;
      window.removeEventListener("message", onMessage);
      window.clearTimeout(timeout);
      frame.remove();
      postForm.remove();
      submitting = false;
      setBusy(false);
      if (ok) {
        // Emit a conversion only after the delivery endpoint confirms success.
        // Never pass names, email addresses, company names or free-text briefs to analytics.
        window.dataLayer = window.dataLayer || [];
        window.dataLayer.push({
          event: "research_enquiry_submit",
          research_type: payload.service,
          target_market: payload.region,
          language: payload.language
        });
        form.reset();
        setStatus("Thank you. Your enquiry has been emailed to our research team. We will review it and follow up.", "success");
      } else {
        setStatus(message || "We could not confirm delivery. Please try again or contact us directly.", "error");
      }
    };
    const onMessage = (messageEvent) => {
      if (messageEvent.source !== frame.contentWindow) return;
      const data = messageEvent.data;
      if (!data || data.type !== "trendpulse-enquiry-result") return;
      finish(data.success === true, data.message);
    };
    window.addEventListener("message", onMessage);
    const timeout = window.setTimeout(() => {
      finish(false, "No confirmation was received. Please try again or contact us directly.");
    }, 25000);

    document.body.append(frame, postForm);
    postForm.submit();
  });
})();
