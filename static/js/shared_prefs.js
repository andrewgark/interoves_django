/*
 * Small preferences shared by interoves.com and ru.interoves.com.
 *
 * localStorage belongs to one origin, so the colour theme, the "hide solved"
 * toggles and the "seen / dismissed" marks of the rules, the 18+ gate, the
 * guest progress transfer and the prompts set on one host were unknown on the
 * other: the theme changed and the popups came back after a switch. Keys on the list below are also kept in the interoves_prefs
 * cookie (Domain=.interoves.com, the same as the session), and every page
 * copies that cookie into its own localStorage before anything reads it:
 * base.html loads this script first in <head>, before the theme.
 *
 * Writers call interovesSharedPrefs.setItem/removeItem where they called
 * localStorage; readers keep reading localStorage. The cookie holds the
 * latest write of each key on either host with its time; a removal stays as
 * a tombstone so the other host forgets the key too. When the cookie gets too
 * long the oldest entries go first: the worst case is a rules window shown
 * once more. Values written before this script existed are seeded into the
 * cookie once per host.
 *
 * Cookie format (no URL-decoding on the server, which never reads it):
 * entries joined by '*', each 'key!value!time' or 'key!time' for a removal,
 * key and value URI-encoded with '!*' escaped too, time in base36 seconds.
 * Local check: node static/js/shared_prefs.test.js
 */
(function (global) {
  'use strict';

  var COOKIE = 'interoves_prefs';
  var SEEDED_KEY = 'interoves_prefs_seeded';
  var MAX_AGE = 400 * 86400;
  var MAX_LENGTH = 3000;
  var EXACT = {
    interoves_color_theme: true,
    interoves_signup_prompt_until: true,
    interoves_channel_prompt_until: true,
    interoves_another_game_until: true,
    interoves_ladder_tutorial_offer: true,
    interoves_nav_rail_nudges: true,
    interoves_abyss_seen: true,
    new_hide_solved: true,
    new_hide_answers: true,
    new_hide_clue_votes: true,
    new_show_salad_votes: true,
    'interoves:censorly:display-preferences:v1': true,
  };
  var PREFIXES = [
    'section_rules_seen_',
    'interoves_18plus_',
    'interoves_club_archive_offer:',
    'interoves_ui_notices:',
    'interoves_anon_migrate_separate:',
    'interoves_anon_migrate_later:',
    'interoves_anon_merge_job:',
  ];

  function isShared(key) {
    key = String(key);
    if (Object.prototype.hasOwnProperty.call(EXACT, key)) return true;
    for (var i = 0; i < PREFIXES.length; i++) {
      if (key.indexOf(PREFIXES[i]) === 0 && key.length > PREFIXES[i].length) return true;
    }
    return false;
  }

  function local() {
    try { return global.localStorage || null; } catch (e) { return null; }
  }

  function now() {
    return Math.floor(Date.now() / 1000);
  }

  function enc(text) {
    return encodeURIComponent(text).replace(/[!*'()~]/g, function (c) {
      return '%' + c.charCodeAt(0).toString(16).toUpperCase();
    });
  }

  function dec(text) {
    try { return decodeURIComponent(text); } catch (e) { return null; }
  }

  function cookieDomain() {
    var host = global.location.hostname;
    return host === 'interoves.com' || /\.interoves\.com$/.test(host) ? '; Domain=.interoves.com' : '';
  }

  function readRaw() {
    try {
      var parts = global.document.cookie ? global.document.cookie.split('; ') : [];
      for (var i = 0; i < parts.length; i++) {
        if (parts[i].indexOf(COOKIE + '=') === 0) return parts[i].slice(COOKIE.length + 1);
      }
    } catch (e) { /* cookies disabled */ }
    return '';
  }

  /* {key: {value: string | null, time: number}}; null value = removed. */
  function parse(raw) {
    var entries = {};
    (raw || '').split('*').forEach(function (item) {
      var fields = item.split('!');
      if (fields.length !== 2 && fields.length !== 3) return;
      var key = dec(fields[0]);
      var time = parseInt(fields[fields.length - 1], 36);
      var value = fields.length === 3 ? dec(fields[1]) : null;
      if (!key || !isShared(key) || isNaN(time) || (fields.length === 3 && value === null)) return;
      if (!entries[key] || entries[key].time <= time) entries[key] = {value: value, time: time};
    });
    return entries;
  }

  function serialize(entries) {
    var keys = Object.keys(entries).sort(function (a, b) {
      return entries[b].time - entries[a].time || (a < b ? -1 : 1);
    });
    var out = '';
    for (var i = 0; i < keys.length; i++) {
      var entry = entries[keys[i]];
      var item = enc(keys[i]) + (entry.value === null ? '' : '!' + enc(entry.value)) + '!' + entry.time.toString(36);
      var next = out ? out + '*' + item : item;
      /* Newest first: what does not fit is the oldest. */
      if (next.length > MAX_LENGTH) break;
      out = next;
    }
    return out;
  }

  function writeRaw(raw) {
    try {
      global.document.cookie = COOKIE + '=' + raw + '; Path=/; Max-Age=' + MAX_AGE +
        cookieDomain() + '; SameSite=Lax' + (global.location.protocol === 'https:' ? '; Secure' : '');
    } catch (e) { /* cookies disabled */ }
  }

  function remember(key, value) {
    var entries = parse(readRaw());
    entries[key] = {value: value, time: Math.max(now(), entries[key] ? entries[key].time : 0)};
    writeRaw(serialize(entries));
  }

  function setItem(key, value) {
    key = String(key);
    value = String(value);
    var store = local();
    if (store) store.setItem(key, value);
    if (isShared(key)) remember(key, value);
  }

  function removeItem(key) {
    key = String(key);
    var store = local();
    if (store) store.removeItem(key);
    if (isShared(key)) remember(key, null);
  }

  function getItem(key) {
    var store = local();
    return store ? store.getItem(String(key)) : null;
  }

  /* Cookie into localStorage; on a host's first run, its own values into the cookie. */
  function sync() {
    var store = local();
    if (!store) return;
    try {
      var raw = readRaw();
      var entries = parse(raw);
      Object.keys(entries).forEach(function (key) {
        var value = entries[key].value;
        if (value === null) {
          if (store.getItem(key) !== null) store.removeItem(key);
        } else if (store.getItem(key) !== value) {
          store.setItem(key, value);
        }
      });
      if (store.getItem(SEEDED_KEY) === '1') return;
      var added = false;
      for (var i = 0; i < store.length; i++) {
        var key = store.key(i);
        if (key && isShared(key) && !entries[key]) {
          /* Older than any real write: a value set on the other host wins. */
          entries[key] = {value: store.getItem(key), time: 0};
          added = true;
        }
      }
      if (added) writeRaw(serialize(entries));
      store.setItem(SEEDED_KEY, '1');
    } catch (e) { /* storage full or disabled: each host keeps its own */ }
  }

  global.interovesSharedPrefs = {
    COOKIE: COOKIE,
    isShared: isShared,
    getItem: getItem,
    setItem: setItem,
    removeItem: removeItem,
    sync: sync,
    _parse: parse,
    _serialize: serialize,
  };
  sync();
})(window);
