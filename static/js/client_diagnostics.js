// What a bug report carries about the page it came from: the last JS errors,
// the viewport, and whatever the game on the page registers. Loaded early on
// every page (no defer) so the error handlers see the page scripts' errors
// and the registry exists before any game script runs.
//
// Bug #556 (2026-12-29): the text of a Цензурка vanished on an iPhone and we
// had nothing to tell a JS error from a paint glitch.
(function (root, factory) {
  // Node tests build their own instance around a fake window.
  if (typeof module === 'object' && module.exports) module.exports = factory;
  else root.InterovesBugDiagnostics = factory(root);
}(typeof window !== 'undefined' ? window : this, function (root) {
  'use strict';

  var MAX_ERRORS = 5;
  var MAX_TEXT = 300;
  var errors = [];
  var providers = {};

  function now() {
    return (root.performance && root.performance.now) ? root.performance.now() : Date.now();
  }

  function clip(value) {
    var text = String(value == null ? '' : value);
    return text.length > MAX_TEXT ? text.slice(0, MAX_TEXT - 1) + '…' : text;
  }

  // A script URL without host, query and release hash: the path names the
  // file, and the page version is reported separately.
  function shortSource(source) {
    var text = String(source || '');
    return text.replace(/^[a-z]+:\/\/[^/]+/i, '').replace(/[?#].*$/, '')
      .replace(/^\/static\/releases\/[0-9a-f]+\//, '/static/');
  }

  function record(kind, message, source, line, column) {
    var entry = {
      kind: kind,
      message: clip(message),
      at: Math.round(now()),
    };
    var file = shortSource(source);
    if (file) entry.source = clip(file + (line ? ':' + line + (column ? ':' + column : '') : ''));
    errors.push(entry);
    if (errors.length > MAX_ERRORS) errors.shift();
  }

  function errorMessage(error) {
    if (!error) return '';
    if (typeof error === 'string') return error;
    var name = error.name || '';
    var message = error.message || '';
    if (name || message) return (name && message ? name + ': ' : name) + message;
    try { return JSON.stringify(error); } catch (e) { return String(error); }
  }

  if (root.addEventListener) {
    root.addEventListener('error', function (event) {
      // A failed <img>/<script> load also fires error, without a message.
      if (!event || (!event.message && !event.error)) return;
      record('error', event.message || errorMessage(event.error), event.filename, event.lineno, event.colno);
    });
    root.addEventListener('unhandledrejection', function (event) {
      record('rejection', errorMessage(event && event.reason));
    });
  }

  function register(name, provider) {
    if (name && typeof provider === 'function') providers[name] = provider;
  }

  function rounded(value) {
    var n = Number(value);
    return isFinite(n) ? Math.round(n) : null;
  }

  function pageInfo() {
    var doc = root.document;
    var viewport = root.visualViewport;
    var info = {
      path: root.location ? clip(root.location.pathname + (root.location.hash || '')) : '',
      uptime_s: Math.round(now() / 1000),
      visibility: doc ? doc.visibilityState : '',
      viewport: [rounded(root.innerWidth), rounded(root.innerHeight)],
      dpr: root.devicePixelRatio || 1,
      scroll_y: rounded(root.scrollY),
      doc_height: doc && doc.documentElement ? rounded(doc.documentElement.scrollHeight) : null,
      page_version: doc && doc.documentElement
        ? clip(doc.documentElement.getAttribute('data-site-deploy-version') || '') : '',
      touch: !!(root.matchMedia && root.matchMedia('(pointer: coarse)').matches),
    };
    if (viewport) {
      info.visual_viewport = [
        rounded(viewport.width), rounded(viewport.height),
        rounded(viewport.offsetTop), Math.round((viewport.scale || 1) * 100) / 100,
      ];
    }
    return info;
  }

  // Everything for one report. A provider that throws is reported, not fatal:
  // the report itself must always go out.
  function collect() {
    var data = { page: pageInfo() };
    var at = now();
    data.errors = errors.map(function (entry) {
      var copy = { kind: entry.kind, message: entry.message, ago_s: Math.round((at - entry.at) / 1000) };
      if (entry.source) copy.source = entry.source;
      return copy;
    });
    Object.keys(providers).forEach(function (name) {
      try {
        data[name] = providers[name]();
      } catch (e) {
        data[name] = { provider_error: clip(errorMessage(e)) };
      }
    });
    return data;
  }

  return {
    register: register,
    collect: collect,
    record: record,
    errors: function () { return errors.slice(); },
  };
}));
