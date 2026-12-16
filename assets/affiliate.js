/* TrendPulse affiliate catalogue UI.
 * Only approved, verified merchant URLs are rendered as outbound links.
 * Click events are pushed to dataLayer when a GTM container is installed.
 */
(function () {
  "use strict";

  const root = document.querySelector("[data-affiliate-catalog]");
  if (!root) return;

  const list = root.querySelector("[data-product-list]");
  const status = root.querySelector("[data-catalog-status]");
  const filters = Array.from(root.querySelectorAll("[data-category-filter]"));
  let activeCategory = "all";
  let products = [];

  function safeHttpsUrl(value) {
    try {
      const url = new URL(value);
      return url.protocol === "https:" ? url.href : null;
    } catch (_) {
      return null;
    }
  }

  function trackClick(product) {
    if (!Array.isArray(window.dataLayer)) return;
    window.dataLayer.push({
      event: "affiliate_outbound_click",
      affiliate_product_id: product.id,
      affiliate_category: product.category,
      affiliate_merchant: product.merchant
    });
  }

  function render() {
    const visible = products.filter(function (product) {
      return activeCategory === "all" || product.category === activeCategory;
    });
    list.replaceChildren();

    if (!visible.length) {
      const empty = document.createElement("p");
      empty.className = "affiliate-empty";
      empty.textContent = "Products are being independently researched and verified. No offers are live yet.";
      list.appendChild(empty);
      return;
    }

    visible.forEach(function (product) {
      const card = document.createElement("article");
      card.className = "affiliate-product";
      const title = document.createElement("h3");
      title.textContent = product.name;
      const detail = document.createElement("p");
      detail.textContent = product.summary || "";
      const meta = document.createElement("p");
      meta.className = "affiliate-meta";
      meta.textContent = product.merchant + " · " + (product.status || "Preview only");
      card.append(title, detail, meta);

      const href = product.approved === true ? safeHttpsUrl(product.affiliate_url) : null;
      if (href) {
        const link = document.createElement("a");
        link.href = href;
        link.rel = "sponsored nofollow noopener";
        link.target = "_blank";
        const linkDisclosure = document.createElement("span");
        linkDisclosure.className = "affiliate-link-disclosure";
        linkDisclosure.textContent = "(paid link)";
        link.textContent = "View offer";
        link.addEventListener("click", function () { trackClick(product); });
        card.append(linkDisclosure, link);
      }
      list.appendChild(card);
    });
  }

  filters.forEach(function (button) {
    button.addEventListener("click", function () {
      activeCategory = button.getAttribute("data-category-filter") || "all";
      filters.forEach(function (item) {
        item.setAttribute("aria-pressed", String(item === button));
      });
      render();
    });
  });

  fetch("../../affiliate/products.json", { cache: "no-store" })
    .then(function (response) {
      if (!response.ok) throw new Error("Catalogue unavailable");
      return response.json();
    })
    .then(function (catalogue) {
      if (!catalogue || catalogue.schema_version !== 1 || !Array.isArray(catalogue.products)) {
        throw new Error("Invalid catalogue");
      }
      products = catalogue.products.filter(function (product) {
        return product && typeof product.id === "string" &&
          typeof product.name === "string" && typeof product.merchant === "string" &&
          typeof product.category === "string";
      });
      if (catalogue.catalog_status === "live" && products.length) {
        status.textContent = "Offers are listed with merchant and price-check details.";
      } else if (products.length) {
        status.textContent = "Product preview · " + products.length + " products submitted · affiliate offers are not live.";
      } else {
        status.textContent = "Affiliate catalogue preview — offers are not live yet.";
      }
      render();
    })
    .catch(function () {
      status.textContent = "The product catalogue is temporarily unavailable.";
      list.textContent = "Please check back later.";
    });
}());
