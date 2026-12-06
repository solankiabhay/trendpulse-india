/* TrendPulse India: bilingual search, category filtering and device-local topic preferences. */
(function () {
  'use strict';
  var PREFERENCES_KEY = 'trendpulse.reader.interests.v1';

  function normalizeInterests(values, allowed) {
    if (!Array.isArray(values) || !Array.isArray(allowed)) { return []; }
    var unique = [];
    values.forEach(function (value) {
      if (typeof value === 'string' && allowed.indexOf(value) !== -1 && unique.indexOf(value) === -1) {
        unique.push(value);
      }
    });
    return unique;
  }

  function matches(item, cat, query, followed) {
    var categoryMatch = cat === 'following'
      ? Array.isArray(followed) && followed.indexOf(item.cat) !== -1
      : (!cat || cat === 'all' || item.cat === cat);
    var needle = String(query || '').trim().toLocaleLowerCase();
    var haystack = String(item.text || '').toLocaleLowerCase();
    return categoryMatch && (!needle || haystack.indexOf(needle) !== -1);
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { matches: matches, normalizeInterests: normalizeInterests };
  }
  if (typeof document === 'undefined') { return; }

  document.addEventListener('DOMContentLoaded', function () {
    var nav = document.getElementById('categories');
    if (!nav) { return; }
    var cards = Array.prototype.slice.call(document.querySelectorAll('main .card[data-cat]'));
    var buttons = Array.prototype.slice.call(nav.querySelectorAll('.cat-btn'));
    var search = document.getElementById('story-search');
    var status = document.getElementById('search-status');
    var preferencePanel = document.querySelector('.reader-personalisation');
    var interestStatus = document.getElementById('interest-status');
    var interestInputs = Array.prototype.slice.call(document.querySelectorAll('[data-interest]'));
    var forYou = document.getElementById('for-you-filter');
    var clearInterests = document.getElementById('clear-interests');
    var allowedInterests = interestInputs.map(function (input) {
      return input.getAttribute('data-interest') || input.value;
    }).filter(Boolean);
    var active = 'all';
    var query = '';
    var followingMode = false;
    var lang = document.documentElement.lang === 'hi' ? 'hi' : 'en';
    var followed = [];
    var storageAvailable = true;

    try {
      var stored = window.localStorage.getItem(PREFERENCES_KEY);
      followed = normalizeInterests(stored ? JSON.parse(stored) : [], allowedInterests);
    } catch (error) {
      followed = [];
      storageAvailable = false;
    }

    var empty = document.createElement('p');
    empty.className = 'empty category-empty';
    empty.hidden = true;
    empty.textContent = lang === 'hi'
      ? 'आपकी खोज से कोई लेख मेल नहीं खाता। दूसरी श्रेणी या शब्द आज़माएँ।'
      : 'No stories match your search. Try another category or search term.';
    nav.parentNode.appendChild(empty);

    function preferenceMessage() {
      if (!interestStatus || !preferencePanel) { return; }
      if (followed.length) {
        if (!storageAvailable) {
          interestStatus.textContent = preferencePanel.getAttribute('data-storage-unavailable') || '';
        } else {
          interestStatus.textContent = (preferencePanel.getAttribute('data-saved-template') || '')
            .replace('__N__', String(followed.length));
        }
      } else {
        interestStatus.textContent = preferencePanel.getAttribute('data-empty-text') || '';
      }
    }

    function updatePreferenceControls() {
      interestInputs.forEach(function (input) {
        input.checked = followed.indexOf(input.getAttribute('data-interest') || input.value) !== -1;
      });
      if (forYou) {
        forYou.disabled = followed.length === 0;
        forYou.setAttribute('aria-pressed', followingMode ? 'true' : 'false');
      }
      if (clearInterests) { clearInterests.disabled = followed.length === 0; }
      preferenceMessage();
    }

    function persistInterests() {
      try {
        window.localStorage.setItem(PREFERENCES_KEY, JSON.stringify(followed));
        storageAvailable = true;
      } catch (error) {
        storageAvailable = false;
      }
      updatePreferenceControls();
    }

    function apply() {
      var visible = 0;
      cards.forEach(function (card) {
        var text = card.getAttribute('data-text') || card.textContent || '';
        var item = { cat: card.getAttribute('data-cat'), text: text };
        card.hidden = !matches(item, followingMode ? 'following' : active, query, followed);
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
      if (followingMode && visible === 0 && preferencePanel) {
        empty.textContent = preferencePanel.getAttribute('data-no-matches') || empty.textContent;
      } else {
        empty.textContent = lang === 'hi'
          ? 'आपकी खोज से कोई लेख मेल नहीं खाता। दूसरी श्रेणी या शब्द आज़माएँ।'
          : 'No stories match your search. Try another category or search term.';
      }
      if (status) {
        status.textContent = query
          ? (lang === 'hi' ? visible + ' लेख मिले' : visible + ' matching stories')
          : '';
      }
      buttons.forEach(function (link) {
        var selected = !followingMode && link.getAttribute('data-cat') === active;
        if (selected) { link.setAttribute('aria-current', 'true'); }
        else { link.removeAttribute('aria-current'); }
      });
      if (forYou) { forYou.setAttribute('aria-pressed', followingMode ? 'true' : 'false'); }
    }

    function syncUrl() {
      var url = new URL(window.location.href);
      if (active && active !== 'all' && !followingMode) { url.searchParams.set('cat', active); }
      else { url.searchParams.delete('cat'); }
      if (query) { url.searchParams.set('q', query); }
      else { url.searchParams.delete('q'); }
      window.history.replaceState({}, '', url.toString());
    }

    buttons.forEach(function (link) {
      link.addEventListener('click', function (event) {
        event.preventDefault();
        followingMode = false;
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
    interestInputs.forEach(function (input) {
      input.addEventListener('change', function () {
        followed = normalizeInterests(
          interestInputs.filter(function (candidate) { return candidate.checked; })
            .map(function (candidate) { return candidate.getAttribute('data-interest') || candidate.value; }),
          allowedInterests
        );
        if (!followed.length) { followingMode = false; }
        persistInterests();
        apply();
      });
    });
    if (clearInterests) {
      clearInterests.addEventListener('click', function () {
        followed = [];
        followingMode = false;
        try {
          window.localStorage.removeItem(PREFERENCES_KEY);
          storageAvailable = true;
        } catch (error) {
          storageAvailable = false;
        }
        updatePreferenceControls();
        syncUrl();
        apply();
      });
    }
    if (forYou) {
      forYou.addEventListener('click', function () {
        if (!followed.length) { return; }
        followingMode = !followingMode;
        active = 'all';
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
    updatePreferenceControls();
    apply();
  });
})();
