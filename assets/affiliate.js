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
  const searchInput = root.querySelector("[data-product-search]");
  const workloadFilter = root.querySelector("[data-workload-filter]");
  const processorFilter = root.querySelector("[data-processor-filter]");
  const ramFilter = root.querySelector("[data-ram-filter]");
  const ssdFilter = root.querySelector("[data-ssd-filter]");
  const resetFilters = root.querySelector("[data-reset-filters]");
  const resultCount = root.querySelector("[data-result-count]");
  const shortlistSummary = root.querySelector("[data-shortlist-summary]");
  let searchQuery = "";
  let activeCategory = "all";
  let products = [];
  const compareBar = root.querySelector("[data-compare-bar]");
  const compareCount = root.querySelector("[data-compare-count]");
  const compareOpen = root.querySelector("[data-compare-open]");
  const compareClear = root.querySelector("[data-compare-clear]");
  const comparison = root.querySelector("[data-comparison]");
  const comparisonTable = root.querySelector("[data-comparison-table]");
  const selected = new Set();
  const compareFields = [["processor","Processor"],["memory","Memory"],["storage","Storage"],["display","Display"]];
  const numericSpec = function (value, pattern) {
    const match = String(value || "").match(pattern);
    return match ? Number(match[1]) : 0;
  };
  const ramGb = function (p) { return numericSpec(p.comparison && p.comparison.memory, /(\\d+(?:\\.\\d+)?)\\s*GB/i); };
  const ssdGb = function (p) {
    const value = String(p.comparison && p.comparison.storage || "");
    const tb = value.match(/(\\d+(?:\\.\\d+)?)\\s*TB/i);
    return tb ? Number(tb[1]) * 1000 : numericSpec(value, /(\\d+(?:\\.\\d+)?)\\s*GB/i);
  };
  const processorText = function (p) { return String(p.comparison && p.comparison.processor || "").toLowerCase(); };
  const gpuVerified = function (p) { return Boolean(p.comparison && p.comparison.gpu && p.comparison.gpu_verified === true); };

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


  function updateCompareControls() {
    compareBar.hidden = selected.size === 0;
    compareCount.textContent = selected.size + " of 3 products selected";
    compareOpen.disabled = selected.size < 2;
  }

  function renderComparison() {
    const chosen = products.filter(function (p) { return selected.has(p.id); });
    if (chosen.length < 2) {
      comparison.hidden = true;
      comparisonTable.replaceChildren();
      return;
    }
    const table = document.createElement("table");
    const caption = document.createElement("caption");
    caption.textContent = "Compare " + chosen.length + " selected laptops";
    table.appendChild(caption);
    const head = document.createElement("thead");
    const header = document.createElement("tr");
    const first = document.createElement("th");
    first.scope = "col";
    first.textContent = "Specification";
    header.appendChild(first);
    chosen.forEach(function (p) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = p.name;
      header.appendChild(th);
    });
    head.appendChild(header);
    table.appendChild(head);
    const body = document.createElement("tbody");
    compareFields.forEach(function (field) {
      const row = document.createElement("tr");
      const label = document.createElement("th");
      label.scope = "row";
      label.textContent = field[1];
      row.appendChild(label);
      chosen.forEach(function (p) {
        const cell = document.createElement("td");
        const value = p.comparison && p.comparison[field[0]];
        cell.textContent = typeof value === "string" && value.trim() ? value : "Not verified";
        row.appendChild(cell);
      });
      body.appendChild(row);
    });
    table.appendChild(body);
    comparisonTable.replaceChildren(table);
    renderShortlist(chosen);
    comparison.hidden = false;
  }

  function renderShortlist(chosen) {
    if (!shortlistSummary) return;
    const heading = document.createElement("h3");
    heading.textContent = "Shortlist insights";
    const intro = document.createElement("p");
    intro.textContent = "Quick observations from the specifications currently recorded—not a product ranking or a guarantee of workload suitability.";
    const list = document.createElement("ul");
    chosen.forEach(function (product) {
      const item = document.createElement("li");
      const known = [];
      const gaps = [];
      const specs = product.comparison || {};
      if (specs.processor) known.push(specs.processor);
      else gaps.push("processor");
      if (specs.memory) known.push(specs.memory);
      else gaps.push("RAM");
      if (specs.storage) known.push(specs.storage);
      else gaps.push("storage");
      ["display", "gpu", "battery", "weight", "warranty", "price"].forEach(function (key) {
        if (!specs[key]) gaps.push(key);
      });
      item.textContent = product.name + " — known: " + (known.join(", ") || "no verified specs") +
        "; still verify: " + (gaps.join(", ") || "no listed gaps");
      list.appendChild(item);
    });
    shortlistSummary.replaceChildren(heading, intro, list);
  }

  function render() {
    const visible = products.filter(function (product) {
      const categoryMatches = activeCategory === "all" || product.category === activeCategory;
      const searchable = [product.name, product.summary, product.category, product.merchant]
        .concat(Object.values(product.comparison || {})).join(" ").toLocaleLowerCase();
      const processor = processorText(product);
      const ram = ramGb(product);
      const storage = ssdGb(product);
      const workload = workloadFilter ? workloadFilter.value : "all";
      const processorChoice = processorFilter ? processorFilter.value : "all";
      const minRam = ramFilter ? Number(ramFilter.value) : 0;
      const minSsd = ssdFilter ? Number(ssdFilter.value) : 0;
      const workloadMatches = workload === "all" ||
        (workload === "coding" && ram >= 16) ||
        (workload === "everyday" && ram >= 8) ||
        (workload === "gaming" && gpuVerified(product));
      const processorMatches = processorChoice === "all" ||
        (processorChoice === "intel" && processor.includes("intel")) ||
        (processorChoice === "amd" && processor.includes("ryzen"));
      return categoryMatches && workloadMatches && processorMatches &&
        ram >= minRam && storage >= minSsd && (!searchQuery || searchable.includes(searchQuery));
    });
    list.replaceChildren();

    if (resultCount) resultCount.textContent = "Showing " + visible.length + " of " + products.length + " products";

    if (!visible.length) {
      const empty = document.createElement("p");
      empty.className = "affiliate-empty";
      empty.textContent = searchQuery
        ? "No products match “" + searchQuery + "”. Try another product name or specification."
        : "Products are being independently researched and verified. No offers are live yet.";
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

      const compareLabel = document.createElement("label");
      compareLabel.className = "affiliate-compare-toggle";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = selected.has(product.id);
      checkbox.setAttribute("aria-label", "Compare " + product.name);
      checkbox.addEventListener("change", function () {
        if (checkbox.checked && selected.size >= 3) {
          checkbox.checked = false;
          compareCount.textContent = "Choose up to 3 products at a time.";
          return;
        }
        if (checkbox.checked) selected.add(product.id);
        else selected.delete(product.id);
        updateCompareControls();
        renderComparison();
      });
      compareLabel.append(checkbox, document.createTextNode("Select to compare"));
      card.appendChild(compareLabel);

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

  if (searchInput) {
    searchInput.addEventListener("input", function () {
      searchQuery = searchInput.value.trim().toLocaleLowerCase();
      render();
    });
  }

  [workloadFilter, processorFilter, ramFilter, ssdFilter].filter(Boolean).forEach(function (control) {
    control.addEventListener("change", render);
  });
  if (resetFilters) {
    resetFilters.addEventListener("click", function () {
      if (searchInput) searchInput.value = "";
      if (workloadFilter) workloadFilter.value = "all";
      if (processorFilter) processorFilter.value = "all";
      if (ramFilter) ramFilter.value = "0";
      if (ssdFilter) ssdFilter.value = "0";
      searchQuery = "";
      activeCategory = "all";
      filters.forEach(function (item) {
        item.setAttribute("aria-pressed", String(item.getAttribute("data-category-filter") === "all"));
      });
      render();
    });
  }

  filters.forEach(function (button) {
    button.addEventListener("click", function () {
      activeCategory = button.getAttribute("data-category-filter") || "all";
      filters.forEach(function (item) {
        item.setAttribute("aria-pressed", String(item === button));
      });
      render();
      updateCompareControls();
    });
  });

  compareOpen.addEventListener("click", function () {
    renderComparison();
    comparison.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  compareClear.addEventListener("click", function () {
    selected.clear();
    updateCompareControls();
    render();
    renderComparison();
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
