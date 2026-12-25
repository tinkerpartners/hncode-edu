// Click-to-run loader for interactive figures (docs/content/).
//
// The renderer (judge/markdown.py) emits, for each reviewed widget on a page
// where interactive figures are on:
//   <div class="content-widget" data-src=".../content-widget/<slug>/<rev>/" ...>
//     <div class="content-widget-bar"><button class="content-widget-run">...</button>...</div>
//     <div class="content-widget-fallback">static fallback</div>
//   </div>
// Nothing runs until the reader presses the button. The widget then gets an
// <iframe sandbox="allow-scripts"> (never allow-same-origin): an opaque origin
// with no access to this page, its cookies or storage. The only message we
// accept back is a height, from that iframe's own window, clamped and
// rate-limited. "Stop" removes the iframe, which is the only reliable way to
// halt arbitrary JS; a widget stuck in a busy loop may still slow the tab.
// CSP cannot stop a frame from navigating itself (location = ..., meta
// refresh, a link): any second "load" means the widget left its document, so
// the iframe is removed. The request has been made by then; code review is
// the control for that, this only keeps a foreign page out of the article.
(function () {
  'use strict';
  if (window.__hncodeContentWidgets) return;
  window.__hncodeContentWidgets = true;

  var MIN_HEIGHT = 80;
  var MAX_HEIGHT = 2000;
  var MAX_MESSAGES_PER_SECOND = 10;
  var running = [];

  function prune() {
    running = running.filter(function (entry) {
      return entry.root.isConnected && entry.iframe.isConnected;
    });
  }

  function entryFor(source) {
    for (var i = 0; i < running.length; i++) {
      if (running[i].iframe.contentWindow === source) return running[i];
    }
    return null;
  }

  function stop(entry) {
    entry.iframe.remove();
    entry.root.classList.remove('content-widget-running');
    entry.button.textContent = entry.root.getAttribute('data-run-label') || 'Run';
    entry.button.setAttribute('aria-pressed', 'false');
    running = running.filter(function (other) { return other !== entry; });
  }

  function start(root, button) {
    prune();
    var limit = parseInt(root.getAttribute('data-max-active'), 10) || 3;
    while (running.length >= limit) stop(running[0]);

    var src = root.getAttribute('data-src') || '';
    // Only our own sandbox endpoint, never an arbitrary URL.
    if (!/^\/content-widget\/[a-z0-9_-]+\/\d+\/$/.test(src)) return;

    var height = parseInt(root.getAttribute('data-height'), 10) || 400;
    var iframe = document.createElement('iframe');
    iframe.setAttribute('sandbox', 'allow-scripts');
    iframe.setAttribute('referrerpolicy', 'no-referrer');
    iframe.setAttribute('title', root.getAttribute('data-title') || 'Interactive figure');
    iframe.className = 'content-widget-frame';
    iframe.style.height = Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, height)) + 'px';
    var loads = 0;
    iframe.addEventListener('load', function () {
      if (++loads > 1) {
        for (var i = 0; i < running.length; i++) {
          if (running[i].iframe === iframe) {
            stop(running[i]);
            break;
          }
        }
      }
    });
    iframe.src = src;

    var bar = root.querySelector('.content-widget-bar');
    root.insertBefore(iframe, bar ? bar.nextSibling : root.firstChild);
    root.classList.add('content-widget-running');
    button.textContent = root.getAttribute('data-stop-label') || 'Stop';
    button.setAttribute('aria-pressed', 'true');
    running.push({ root: root, iframe: iframe, button: button, windowStart: 0, count: 0 });
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest && event.target.closest('.content-widget-run');
    if (!button) return;
    var root = button.closest('.content-widget');
    if (!root || !root.getAttribute('data-src')) return;
    event.preventDefault();
    prune();
    for (var i = 0; i < running.length; i++) {
      if (running[i].root === root) {
        stop(running[i]);
        return;
      }
    }
    start(root, button);
  });

  window.addEventListener('message', function (event) {
    // Sandboxed frames have the opaque origin "null", so the origin proves
    // nothing: identify the sender by its window instead.
    var entry = entryFor(event.source);
    if (!entry) return;
    var data = event.data;
    if (!data || typeof data !== 'object' || data.type !== 'hncode-widget:resize') return;
    var height = data.height;
    if (typeof height !== 'number' || !isFinite(height)) return;
    var now = Date.now();
    if (now - entry.windowStart > 1000) {
      entry.windowStart = now;
      entry.count = 0;
    }
    if (++entry.count > MAX_MESSAGES_PER_SECOND) return;
    height = Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, Math.round(height)));
    entry.iframe.style.height = height + 'px';
  });

  // Back/forward cache: a restored page should not resurrect running code.
  window.addEventListener('pagehide', function () {
    running.slice().forEach(stop);
  });
})();
