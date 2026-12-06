/* TrendPulse India: bilingual search and category filtering across fresh stories and archive. */
(function () {
  'use strict';
  function matches(item, cat, query) {
    var categoryMatch = !cat || cat === 'all' || item.cat === cat;
    var needle = String(query || '').trim().toLocaleLowerCase();
    var haystack = String(item.text || '').toLocaleLowerCase();
    return categoryMatch && (!needle || haystack.indexOf(needle) !== -1);
  }
  /* Story counts per category for the current search text, counting each story once even if it appears in two sections. */
  function counts(items, query) {
    var seen = {};
    var result = { all: 0 };
    items.forEach(function (item) {
      var key = item.id || item.text;
      if (seen[key] || !matches(item, 'all', query)) { return; }
      seen[key] = true;
      result.all += 1;
      result[item.cat] = (result[item.cat] || 0) + 1;
    });
    return result;
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { matches: matches, counts: counts };
  }
  if (typeof document === 'undefined') { return; }

  var TEXT = {
    en: { none: 'No stories match your search. Try another category or search term.', clear: 'Clear filters',
          showing: function (n, m) { return 'Showing ' + n + ' of ' + m + ' stories'; } },
    hi: { none: 'आपकी खोज से कोई लेख मेल नहीं खाता। दूसरी श्रेणी या शब्द आज़माएँ।', clear: 'फ़िल्टर हटाएँ',
          showing: function (n, m) { return m + ' में से ' + n + ' लेख'; } }
  };

  document.addEventListener('DOMContentLoaded', function () {
    var nav = document.getElementById('categories');
    if (!nav) { return; }
    var cards = Array.prototype.slice.call(document.querySelectorAll('main .card[data-cat]'));
    var buttons = Array.prototype.slice.call(nav.querySelectorAll('.cat-btn'));
    var search = document.getElementById('story-search');
    var clearBtn = document.querySelector('.search-clear');
    var status = document.getElementById('search-status');
    var active = 'all';
    var query = '';
    var lang = document.documentElement.lang === 'hi' ? 'hi' : 'en';
    var t = TEXT[lang];

    var items = cards.map(function (card) {
      var link = card.querySelector('a[href]');
      return { id: link ? link.getAttribute('href') : '', cat: card.getAttribute('data-cat'),
               text: card.getAttribute('data-text') || card.textContent || '' };
    });
    var total = counts(items, '').all;

    var empty = document.createElement('div');
    empty.className = 'empty category-empty';
    empty.hidden = true;
    var emptyText = document.createElement('p');
    emptyText.textContent = t.none;
    var emptyBtn = document.createElement('button');
    emptyBtn.type = 'button';
    emptyBtn.className = 'empty-clear';
    emptyBtn.textContent = t.clear;
    empty.appendChild(emptyText);
    empty.appendChild(emptyBtn);
    nav.parentNode.appendChild(empty);

    buttons.forEach(function (button) {
      var badge = document.createElement('span');
      badge.className = 'cat-count';
      badge.setAttribute('aria-hidden', 'true');
      button.appendChild(badge);
    });

    function apply() {
      var visible = 0;
      var seen = {};
      cards.forEach(function (card, index) {
        var item = items[index];
        card.hidden = !matches(item, active, query);
        if (!card.hidden && !seen[item.id || index]) { seen[item.id || index] = true; visible += 1; }
      });
      document.querySelectorAll('main section').forEach(function (section) {
        var sectionCards = section.querySelectorAll('.card[data-cat]');
        if (sectionCards.length) {
          section.hidden = !Array.prototype.some.call(sectionCards, function (card) { return !card.hidden; });
        }
      });
      empty.hidden = visible > 0;
      var filtered = query || active !== 'all';
      if (status) { status.textContent = filtered ? t.showing(visible, total) : ''; }
      var byCat = counts(items, query);
      buttons.forEach(function (link) {
        var key = link.getAttribute('data-cat');
        var n = byCat[key] || 0;
        var badge = link.querySelector('.cat-count');
        if (badge) { badge.textContent = String(n); }
        link.classList.toggle('is-empty', n === 0 && key !== 'all');
        if (key === active) { link.setAttribute('aria-current', 'true'); }
        else { link.removeAttribute('aria-current'); }
      });
      if (clearBtn) { clearBtn.hidden = !(search && search.value); }
    }

    function syncUrl() {
      var url = new URL(window.location.href);
      if (active && active !== 'all') { url.searchParams.set('cat', active); }
      else { url.searchParams.delete('cat'); }
      if (query) { url.searchParams.set('q', query); }
      else { url.searchParams.delete('q'); }
      window.history.replaceState({}, '', url.toString());
    }

    function reset() {
      active = 'all';
      query = '';
      if (search) { search.value = ''; }
      syncUrl();
      apply();
    }

    buttons.forEach(function (link) {
      link.addEventListener('click', function (event) {
        event.preventDefault();
        active = link.getAttribute('data-cat') || 'all';
        syncUrl();
        apply();
        if (nav.scrollWidth > nav.clientWidth && link.scrollIntoView) {
          link.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' });
        }
      });
    });
    if (search) {
      search.addEventListener('input', function () {
        query = search.value.trim();
        syncUrl();
        apply();
      });
      search.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
          if (search.value) { event.preventDefault(); search.value = ''; query = ''; syncUrl(); apply(); }
          else { search.blur(); }
        }
      });
    }
    if (clearBtn) {
      clearBtn.addEventListener('click', function () {
        if (search) { search.value = ''; search.focus(); }
        query = '';
        syncUrl();
        apply();
      });
    }
    emptyBtn.addEventListener('click', function () { reset(); if (search) { search.focus(); } });

    document.addEventListener('keydown', function (event) {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey || !search) { return; }
      var tag = (event.target && event.target.tagName) || '';
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (event.target && event.target.isContentEditable)) { return; }
      event.preventDefault();
      search.focus();
      search.select();
    });
    function focusFromHash() {
      if (window.location.hash === '#story-search' && search) {
        search.focus({ preventScroll: false });
      }
    }
    window.addEventListener('hashchange', focusFromHash);

    var params = new URLSearchParams(window.location.search);
    var requested = params.get('cat');
    if (requested && buttons.some(function (button) { return button.getAttribute('data-cat') === requested; })) { active = requested; }
    query = params.get('q') || '';
    if (search) { search.value = query; }
    apply();
    focusFromHash();
  });
})();
