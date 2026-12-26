/* TrendPulse India: bilingual search and category filtering across fresh stories and archive. */
(function () {
  'use strict';
  function matches(item, cat, query) {
    var categoryMatch = !cat || cat === 'all' || item.cat === cat;
    var needle = String(query || '').trim().toLocaleLowerCase();
    var haystack = String(item.text || '').toLocaleLowerCase();
    return categoryMatch && (!needle || haystack.indexOf(needle) !== -1);
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { matches: matches };
  }
  if (typeof document === 'undefined') { return; }

  document.addEventListener('DOMContentLoaded', function () {
    // Track only external links in an article's source list; do not track internal navigation.
    document.addEventListener('click', function (event) {
      var sourceLink = event.target && event.target.closest
        ? event.target.closest('main article.post > ul a[href]')
        : null;
      if (!sourceLink) { return; }
      var destination;
      try { destination = new URL(sourceLink.href, window.location.href); }
      catch (error) { return; }
      if ((destination.protocol !== 'http:' && destination.protocol !== 'https:') ||
          destination.origin === window.location.origin) { return; }
      window.dataLayer = window.dataLayer || [];
      window.dataLayer.push({
        event: 'outbound_source_click',
        source_url: destination.href,
        source_domain: destination.hostname,
        link_text: (sourceLink.textContent || '').trim().slice(0, 160),
        page_path: window.location.pathname
      });
    });

    var menu = document.getElementById('primary-navigation');
    var menuToggle = document.querySelector('.menu-toggle');
    var menuClose = document.querySelector('.menu-close');
    if (menu && menuToggle) {
      document.documentElement.classList.add('menu-ready');
      var lastFocus = null;
      function closeMenu() {
        document.body.classList.remove('menu-open');
        menuToggle.setAttribute('aria-expanded', 'false');
        if (lastFocus) { lastFocus.focus(); }
      }
      function openMenu() {
        lastFocus = document.activeElement;
        document.body.classList.add('menu-open');
        menuToggle.setAttribute('aria-expanded', 'true');
        var first = menu.querySelector('a,button');
        if (first) { first.focus(); }
      }
      menuToggle.addEventListener('click', function () {
        if (menuToggle.getAttribute('aria-expanded') === 'true') { closeMenu(); }
        else { openMenu(); }
      });
      if (menuClose) { menuClose.addEventListener('click', closeMenu); }
      menu.querySelectorAll('a').forEach(function (link) {
        link.addEventListener('click', closeMenu);
      });
      document.addEventListener('keydown', function (event) {
        if (!document.body.classList.contains('menu-open')) { return; }
        if (event.key === 'Escape') { closeMenu(); return; }
        if (event.key === 'Tab') {
          var focusable = Array.prototype.slice.call(menu.querySelectorAll('a,button')).filter(function (el) {
            return !el.disabled && el.offsetParent !== null;
          });
          if (!focusable.length) { event.preventDefault(); return; }
          var first = focusable[0], last = focusable[focusable.length - 1];
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
        }
      });
      document.addEventListener('click', function (event) {
        if (document.body.classList.contains('menu-open') &&
            !menu.contains(event.target) && !menuToggle.contains(event.target)) { closeMenu(); }
      });
    }
    var nav = document.getElementById('categories');
    if (!nav) { return; }
    var cards = Array.prototype.slice.call(document.querySelectorAll('main .card[data-cat]'));
    var buttons = Array.prototype.slice.call(nav.querySelectorAll('.cat-btn'));
    var search = document.getElementById('story-search');
    var status = document.getElementById('search-status');
    var active = 'all';
    var query = '';
    var lang = document.documentElement.lang === 'hi' ? 'hi' : 'en';
    var empty = document.createElement('p');
    empty.className = 'empty category-empty';
    empty.hidden = true;
    empty.textContent = lang === 'hi'
      ? 'आपकी खोज से कोई लेख मेल नहीं खाता। दूसरी श्रेणी या शब्द आज़माएँ।'
      : 'No stories match your search. Try another category or search term.';
    nav.parentNode.appendChild(empty);

    function apply() {
      var visible = 0;
      cards.forEach(function (card) {
        var text = card.getAttribute('data-text') || card.textContent || '';
        card.hidden = !matches({ cat: card.getAttribute('data-cat'), text: text }, active, query);
        if (!card.hidden) { visible += 1; }
      });
      document.querySelectorAll('main section').forEach(function (section) {
        var sectionCards = section.querySelectorAll('.card[data-cat]');
        if (sectionCards.length) {
          section.hidden = !Array.prototype.some.call(sectionCards, function (card) {
            return !card.hidden;
          });
        }
      });
      empty.hidden = visible > 0;
      if (status) {
        status.textContent = query
          ? (lang === 'hi' ? visible + ' लेख मिले' : visible + ' matching stories')
          : '';
      }
      buttons.forEach(function (link) {
        var selected = link.getAttribute('data-cat') === active;
        if (selected) { link.setAttribute('aria-current', 'true'); }
        else { link.removeAttribute('aria-current'); }
      });
    }

    function syncUrl() {
      var url = new URL(window.location.href);
      if (active && active !== 'all') { url.searchParams.set('cat', active); }
      else { url.searchParams.delete('cat'); }
      if (query) { url.searchParams.set('q', query); }
      else { url.searchParams.delete('q'); }
      window.history.replaceState({}, '', url.toString());
    }

    buttons.forEach(function (link) {
      link.addEventListener('click', function (event) {
        event.preventDefault();
        active = link.getAttribute('data-cat') || 'all';
        syncUrl();
        apply();
      });
    });
    if (search) {
      search.addEventListener('input', function () {
        query = search.value.trim();
        syncUrl();
        apply();
      });
    }
    var params = new URLSearchParams(window.location.search);
    var requested = params.get('cat');
    if (requested && buttons.some(function (button) {
      return button.getAttribute('data-cat') === requested;
    })) { active = requested; }
    query = params.get('q') || '';
    if (search) { search.value = query; }
    apply();
  });
})();
