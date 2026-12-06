/* TrendPulse India: search, category filtering, and privacy-first reader actions. */
(function () {
  'use strict';

  var SAVED_KEY = 'trendpulse:saved-stories:v1';

  function matches(item, cat, query) {
    var categoryMatch = !cat || cat === 'all' || item.cat === cat;
    var needle = String(query || '').trim().toLocaleLowerCase();
    var haystack = String(item.text || '').toLocaleLowerCase();
    return categoryMatch && (!needle || haystack.indexOf(needle) !== -1);
  }

  function normalizeStoryPath(path) {
    var value = String(path || '').trim().split(/[?#]/, 1)[0];
    if (!value) { return ''; }
    return value.charAt(0) === '/' ? value : '/' + value;
  }

  function isStorySaved(paths, path) {
    var wanted = normalizeStoryPath(path);
    return !!wanted && Array.isArray(paths) && paths.indexOf(wanted) !== -1;
  }

  function toggleSavedPath(paths, path) {
    var current = Array.isArray(paths) ? paths.slice() : [];
    var wanted = normalizeStoryPath(path);
    if (!wanted) { return current; }
    var index = current.indexOf(wanted);
    if (index >= 0) { current.splice(index, 1); }
    else { current.push(wanted); }
    return current;
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      matches: matches,
      normalizeStoryPath: normalizeStoryPath,
      isStorySaved: isStorySaved,
      toggleSavedPath: toggleSavedPath
    };
  }
  if (typeof document === 'undefined') { return; }

  function loadSavedPaths() {
    try {
      var value = JSON.parse(window.localStorage.getItem(SAVED_KEY) || '[]');
      return Array.isArray(value)
        ? value.map(normalizeStoryPath).filter(function (path, index, all) {
            return !!path && all.indexOf(path) === index;
          })
        : [];
    } catch (error) {
      return [];
    }
  }

  function storeSavedPaths(paths) {
    try {
      window.localStorage.setItem(SAVED_KEY, JSON.stringify(paths));
      return true;
    } catch (error) {
      return false;
    }
  }

  function cardStoryPath(card) {
    var link = card.querySelector('h3 a[href]');
    if (!link) { return ''; }
    try {
      return normalizeStoryPath(new URL(link.href, window.location.href).pathname);
    } catch (error) {
      return '';
    }
  }

  function button(label, action, title) {
    var control = document.createElement('button');
    control.type = 'button';
    control.className = 'reader-action reader-action-' + action;
    control.setAttribute('data-reader-action', action);
    control.setAttribute('title', title);
    control.textContent = label;
    return control;
  }

  function copyLink(value, callback) {
    if (window.navigator.clipboard && window.isSecureContext) {
      window.navigator.clipboard.writeText(value).then(function () {
        callback(true);
      }).catch(function () {
        callback(false);
      });
      return;
    }
    var field = document.createElement('textarea');
    field.value = value;
    field.setAttribute('aria-hidden', 'true');
    field.style.position = 'fixed';
    field.style.opacity = '0';
    document.body.appendChild(field);
    field.select();
    var copied = false;
    try { copied = document.execCommand('copy'); } catch (error) { copied = false; }
    field.remove();
    callback(copied);
  }

  document.addEventListener('DOMContentLoaded', function () {
    var nav = document.getElementById('categories');
    if (!nav) { return; }

    var cards = Array.prototype.slice.call(document.querySelectorAll('main .card[data-cat]'));
    var buttons = Array.prototype.slice.call(nav.querySelectorAll('.cat-btn'));
    var search = document.getElementById('story-search');
    var status = document.getElementById('search-status');
    var active = 'all';
    var query = '';
    var savedOnly = false;
    var savedPaths = loadSavedPaths();
    var lang = document.documentElement.lang === 'hi' ? 'hi' : 'en';
    var labels = lang === 'hi'
      ? {
          save: '☆ सहेजें', saved: '✓ सहेजा गया', share: '↗ साझा करें',
          savedToggle: 'सहेजी गई खबरें', savedEmpty: 'अभी कोई खबर सेव नहीं है। किसी खबर पर ☆ सहेजें चुनकर उसे बाद में पढ़ें।',
          copied: 'लिंक कॉपी हो गया।', copyFailed: 'लिंक कॉपी नहीं हो सका। इस पेज का पता कॉपी करें।',
          shareFailed: 'शेयर नहीं हो सका।', storageFailed: 'इस ब्राउज़र में खबर सेव नहीं हो सकी।'
        }
      : {
          save: '☆ Save', saved: '✓ Saved', share: '↗ Share',
          savedToggle: 'Saved', savedEmpty: 'No saved stories yet. Choose ☆ Save on any story to read it later.',
          copied: 'Story link copied.', copyFailed: 'Could not copy the link. Copy it from the address bar.',
          shareFailed: 'The story could not be shared.', storageFailed: 'This browser could not save the story.'
        };

    var empty = document.createElement('p');
    empty.className = 'empty category-empty';
    empty.hidden = true;
    nav.parentNode.appendChild(empty);

    var readerStatus = document.createElement('p');
    readerStatus.className = 'reader-status';
    readerStatus.setAttribute('role', 'status');
    readerStatus.setAttribute('aria-live', 'polite');
    nav.parentNode.appendChild(readerStatus);

    var savedToggle = document.createElement('button');
    savedToggle.type = 'button';
    savedToggle.className = 'cat-btn saved-toggle';
    savedToggle.setAttribute('aria-pressed', 'false');
    nav.appendChild(savedToggle);

    function updateSavedLabels() {
      savedToggle.textContent = labels.savedToggle + ' (' + savedPaths.length + ')';
      savedToggle.setAttribute('aria-pressed', savedOnly ? 'true' : 'false');
      cards.forEach(function (card) {
        var path = card.getAttribute('data-story-path') || '';
        var save = card.querySelector('[data-reader-action="save"]');
        if (!save) { return; }
        var saved = isStorySaved(savedPaths, path);
        save.textContent = saved ? labels.saved : labels.save;
        save.setAttribute('aria-pressed', saved ? 'true' : 'false');
        save.setAttribute('aria-label', saved ? labels.saved : labels.save);
      });
    }

    function showMessage(message) {
      readerStatus.textContent = message || '';
    }

    cards.forEach(function (card) {
      var path = cardStoryPath(card);
      if (!path || card.querySelector('.reader-actions')) { return; }
      card.setAttribute('data-story-path', path);

      var actions = document.createElement('div');
      actions.className = 'reader-actions';
      var save = button(labels.save, 'save', labels.save);
      save.setAttribute('aria-pressed', 'false');
      var share = button(labels.share, 'share', labels.share);
      actions.appendChild(save);
      actions.appendChild(share);
      card.appendChild(actions);

      save.addEventListener('click', function () {
        var next = toggleSavedPath(savedPaths, path);
        if (!storeSavedPaths(next)) {
          showMessage(labels.storageFailed);
          return;
        }
        savedPaths = next;
        showMessage('');
        updateSavedLabels();
        apply();
      });

      share.addEventListener('click', function () {
        var title = (card.querySelector('h3') || {}).textContent || document.title;
        var url = new URL(path, window.location.origin).toString();
        if (window.navigator.share) {
          window.navigator.share({ title: title, text: title, url: url }).then(function () {
            showMessage('');
          }).catch(function (error) {
            if (!error || error.name !== 'AbortError') { showMessage(labels.shareFailed); }
          });
        } else {
          copyLink(url, function (copied) {
            showMessage(copied ? labels.copied : labels.copyFailed);
          });
        }
      });
    });

    function apply() {
      var visible = 0;
      cards.forEach(function (card) {
        var text = card.getAttribute('data-text') || card.textContent || '';
        var path = card.getAttribute('data-story-path') || cardStoryPath(card);
        var savedMatch = !savedOnly || isStorySaved(savedPaths, path);
        card.hidden = !savedMatch || !matches({ cat: card.getAttribute('data-cat'), text: text }, active, query);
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
      if (visible === 0) {
        empty.textContent = savedOnly ? labels.savedEmpty : (lang === 'hi'
          ? 'आपकी खोज से कोई लेख मेल नहीं खाता। दूसरी श्रेणी या शब्द आज़माएँ।'
          : 'No stories match your search. Try another category or search term.');
      }
      if (status) {
        status.textContent = savedOnly
          ? (lang === 'hi' ? visible + ' सेव की गई खबरें दिखाई जा रही हैं' : 'Showing ' + visible + ' saved stories')
          : query
            ? (lang === 'hi' ? visible + ' लेख मिले' : visible + ' matching stories')
            : '';
      }
      buttons.forEach(function (link) {
        var selected = link.getAttribute('data-cat') === active;
        if (selected) { link.setAttribute('aria-current', 'true'); }
        else { link.removeAttribute('aria-current'); }
      });
      updateSavedLabels();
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
        savedOnly = false;
        syncUrl();
        apply();
      });
    });

    savedToggle.addEventListener('click', function () {
      savedOnly = !savedOnly;
      showMessage('');
      apply();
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
    updateSavedLabels();
    apply();
  });
})();
