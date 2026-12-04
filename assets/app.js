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
