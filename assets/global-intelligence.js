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
  const setBusy = (busy) => {
    if (!button) return;
    button.disabled = busy;
    button.setAttribute("aria-busy", String(busy));
    button.textContent = busy ? "Submitting securely…" : originalLabel;
  };
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const values = new FormData(form);
    if (String(values.get("website") || "").trim()) return;
    const payload = {
      name: String(values.get("name") || "").trim(),
      email: String(values.get("email") || "").trim(),
      company: String(values.get("company") || "").trim(),
      region: String(values.get("region") || "").trim(),
      service: String(values.get("service") || "").trim(),
      brief: String(values.get("brief") || "").trim(),
      page_url: window.location.href,
      referrer: document.referrer || "",
      language: document.documentElement.lang || "en"
    };
    if (!endpoint) {
      setStatus("The secure enquiry service is not connected yet. This form has not stored your enquiry. Please contact us directly.", "warning");
      return;
    }
    setBusy(true);
    setStatus("Sending your enquiry…", "info");
    try {
      const response = await fetch(endpoint.replace(/\/$/, "") + "/api/leads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "omit",
        mode: "cors"
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.success) {
        throw new Error(result.error || "The enquiry could not be submitted.");
      }
      form.reset();
      setStatus("Thank you. Your enquiry email has been sent to our research team. We will review it and follow up.", "success");
    } catch (error) {
      setStatus(error && error.message ? error.message : "Submission failed. Please try again or contact us directly.", "error");
    } finally {
      setBusy(false);
    }
  });
})();
