/**
 * TrendPulse Intelligence enquiry mailer.
 * Set ENQUIRY_TO under Apps Script > Project Settings > Script Properties.
 * This endpoint is called directly by the website using a hidden form iframe.
 */
function doPost(e) {
  var success = false;
  var message = "Unable to send enquiry. Please try again.";
  try {
    var item = (e && e.parameter) || {};
    var recipient = PropertiesService.getScriptProperties().getProperty("ENQUIRY_TO") || "";

    // Reject the hidden honeypot field used to filter basic automated spam.
    if (clean(item.website, 200)) {
      return response(false, "Submission rejected.");
    }
    var name = clean(item.name, 120);
    var email = clean(item.email, 254).toLowerCase();
    var company = clean(item.company, 160);
    var region = clean(item.region, 120);
    var service = clean(item.service, 120);
    var brief = clean(item.brief, 4000);

    if (!recipient) {
      message = "The enquiry mailbox is not configured.";
    } else if (!name || !/^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/.test(email) || !service || !region || !brief) {
      message = "Please check the enquiry details and try again.";
    } else {
      var body = [
        "New Global Intelligence research enquiry", "",
        "Name: " + name, "Email: " + email,
        "Company: " + (company || "Not provided"),
        "Research type: " + service, "Target market: " + region, "",
        "Research brief:", brief, "",
        "Website page: " + clean(item.page_url, 1000),
        "Referrer: " + clean(item.referrer, 1000),
        "Language: " + clean(item.language, 12)
      ].join("\\n");

      MailApp.sendEmail({
        to: recipient,
        subject: "New Global Intelligence enquiry — " + service,
        body: body,
        replyTo: email,
        name: "TrendPulse Intelligence"
      });
      success = true;
      message = "Your enquiry email has been sent.";
    }
  } catch (error) {
    message = "Unable to send enquiry. Please try again.";
  }
  return response(success, message);
}

function clean(value, maxLength) {
  return String(value || "").trim().slice(0, maxLength);
}

function response(success, message) {
  var payload = JSON.stringify({
    type: "trendpulse-enquiry-result",
    success: success,
    message: message
  });
  var html = '<!doctype html><html><head><meta charset="utf-8"></head><body>' +
    '<script>window.parent.postMessage(' + payload + ', "*");</script>' +
    '</body></html>';
  return HtmlService.createHtmlOutput(html)
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}
