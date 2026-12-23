/**
 * TrendPulse Intelligence enquiry mailer.
 * Add ENQUIRY_SHARED_SECRET and ENQUIRY_TO under Apps Script > Project Settings > Script Properties.
 */
function doPost(e) {
  try {
    var payload = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    var props = PropertiesService.getScriptProperties();
    var expected = props.getProperty("ENQUIRY_SHARED_SECRET") || "";
    var recipient = props.getProperty("ENQUIRY_TO") || "";
    if (!expected || !recipient || payload.secret !== expected) {
      return output({ success: false, error: "Unauthorized or not configured." });
    }

    var item = payload.enquiry || {};
    var name = clean(item.name, 120);
    var email = clean(item.email, 254).toLowerCase();
    var company = clean(item.company, 160);
    var region = clean(item.region, 120);
    var service = clean(item.service, 120);
    var brief = clean(item.brief, 4000);
    if (!name || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || !service || !region || !brief) {
      return output({ success: false, error: "Invalid enquiry details." });
    }

    var body = [
      "New Global Intelligence research enquiry", "",
      "Name: " + name, "Email: " + email,
      "Company: " + (company || "Not provided"),
      "Research type: " + service, "Target market: " + region, "",
      "Research brief:", brief, "",
      "Website page: " + clean(item.page_url, 1000),
      "Referrer: " + clean(item.referrer, 1000),
      "Language: " + clean(item.language, 12)
    ].join("\n");

    MailApp.sendEmail({
      to: recipient,
      subject: "New Global Intelligence enquiry — " + service,
      body: body,
      replyTo: email,
      name: "TrendPulse Intelligence"
    });
    return output({ success: true });
  } catch (error) {
    return output({ success: false, error: "Unable to send enquiry email." });
  }
}

function clean(value, maxLength) {
  return String(value || "").trim().slice(0, maxLength);
}

function output(value) {
  return ContentService.createTextOutput(JSON.stringify(value))
    .setMimeType(ContentService.MimeType.JSON);
}
