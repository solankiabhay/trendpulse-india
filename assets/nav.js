/* TrendPulse India: accessible mobile side menu (drawer). Without JavaScript the menu stays a normal wrapped link list. */
(function () {
  'use strict';
  if (typeof document === 'undefined') { return; }

  function focusable(root) {
    return Array.prototype.slice.call(root.querySelectorAll('a[href], button:not([disabled])')).filter(function (el) {
      return el.getClientRects().length > 0;
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    var toggle = document.querySelector('.nav-toggle');
    var drawer = document.getElementById('site-drawer');
    var overlay = document.querySelector('.drawer-overlay');
    if (!toggle || !drawer) { return; }
    var closeBtn = drawer.querySelector('.drawer-close');
    var query = window.matchMedia ? window.matchMedia('(max-width: 56rem)') : null;
    var returnFocus = null;

    function isOpen() { return document.body.classList.contains('nav-open'); }

    function setOpen(open) {
      if (open === isOpen()) { return; }
      document.body.classList.toggle('nav-open', open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      toggle.setAttribute('aria-label', open ? toggle.getAttribute('data-label-close') : toggle.getAttribute('data-label-open'));
      if (overlay) { overlay.hidden = !open; }
      ['main', 'footer'].forEach(function (tag) {
        var el = tag === 'main' ? document.getElementById('main') : document.querySelector('.site-footer');
        if (!el) { return; }
        if (open) { el.setAttribute('inert', ''); } else { el.removeAttribute('inert'); }
      });
      if (open) {
        returnFocus = document.activeElement;
        var first = closeBtn || focusable(drawer)[0];
        if (first) { first.focus(); }
      } else if (returnFocus && document.contains(returnFocus)) {
        toggle.focus();
        returnFocus = null;
      }
    }

    toggle.addEventListener('click', function () { setOpen(!isOpen()); });
    if (closeBtn) { closeBtn.addEventListener('click', function () { setOpen(false); }); }
    if (overlay) { overlay.addEventListener('click', function () { setOpen(false); }); }
    drawer.addEventListener('click', function (event) {
      var link = event.target.closest ? event.target.closest('a[href]') : null;
      if (link) { setOpen(false); }
    });
    document.addEventListener('keydown', function (event) {
      if (!isOpen()) { return; }
      if (event.key === 'Escape') { event.preventDefault(); setOpen(false); return; }
      if (event.key !== 'Tab') { return; }
      var items = focusable(drawer).concat([toggle]);
      var first = items[0];
      var last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    });
    if (query) {
      var onChange = function (e) { if (!e.matches) { setOpen(false); } };
      if (query.addEventListener) { query.addEventListener('change', onChange); }
      else if (query.addListener) { query.addListener(onChange); }
    }
  });
})();
