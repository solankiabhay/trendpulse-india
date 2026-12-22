(() => {
  "use strict";
  const form = document.getElementById("gi-request-form");
  if (!form) return;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const root = form.closest(".global-intelligence");
    const email = root && root.dataset.contactEmail;
    const status = document.getElementById("gi-form-status");
    if (!email) {
      if (status) status.textContent = "Please use the contact page to send your research enquiry.";
      return;
    }
    const values = new FormData(form);
    const lines = [
      "Global Intelligence research enquiry",
      "",
      "Name: " + values.get("name"),
      "Company: " + (values.get("company") || "Not provided"),
      "Business email: " + values.get("email"),
      "Markets: " + values.get("region"),
      "Research requirement: " + values.get("service"),
      "",
      "Business decision / brief:",
      values.get("brief")
    ];
    const subject = encodeURIComponent("Private research enquiry — " + values.get("service"));
    const body = encodeURIComponent(lines.join("\n"));
    if (status) status.textContent = "Your email application should open with the enquiry draft. Review it and send when ready.";
    window.location.href = "mailto:" + encodeURIComponent(email) + "?subject=" + subject + "&body=" + body;
  });
})();
