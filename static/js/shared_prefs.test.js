'use strict';

// shared_prefs.js with two hosts sharing one cookie jar, each with its own
// localStorage. Run: node static/js/shared_prefs.test.js

var assert = require('assert');
var fs = require('fs');
var path = require('path');
var vm = require('vm');

var SOURCE = fs.readFileSync(path.join(__dirname, 'shared_prefs.js'), 'utf8');

function cookieJar() {
  return {values: {}, writes: []};
}

function storage(initial) {
  var data = Object.assign({}, initial || {});
  return {
    data: data,
    get length() { return Object.keys(data).length; },
    key: function (i) { return Object.keys(data)[i] || null; },
    getItem: function (k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
    setItem: function (k, v) { data[k] = String(v); },
    removeItem: function (k) { delete data[k]; },
  };
}

// One page load: runs the script on `host` with this jar and storage.
function page(host, jar, store, clock) {
  var document = {};
  Object.defineProperty(document, 'cookie', {
    get: function () {
      return Object.keys(jar.values).map(function (name) { return name + '=' + jar.values[name]; }).join('; ');
    },
    set: function (text) {
      jar.writes.push(text);
      var first = text.split('; ')[0];
      var eq = first.indexOf('=');
      jar.values[first.slice(0, eq)] = first.slice(eq + 1);
    },
  });
  var window = {
    document: document,
    localStorage: store,
    location: {hostname: host, protocol: 'https:'},
  };
  var context = {
    window: window,
    encodeURIComponent: encodeURIComponent,
    decodeURIComponent: decodeURIComponent,
    Date: {now: function () { return clock.ms; }},
    Math: Math,
    Object: Object,
    parseInt: parseInt,
    isNaN: isNaN,
    String: String,
  };
  vm.runInNewContext(SOURCE, context);
  return window.interovesSharedPrefs;
}

function clockAt(seconds) {
  return {ms: seconds * 1000};
}

var tests = [];
function test(name, fn) { tests.push([name, fn]); }

test('a theme set on one host is the theme on the other', function () {
  var jar = cookieJar();
  var clock = clockAt(1765700000);
  var intl = storage();
  page('interoves.com', jar, intl, clock).setItem('interoves_color_theme', 'dark');
  assert.strictEqual(intl.getItem('interoves_color_theme'), 'dark');
  assert.ok(/; Domain=\.interoves\.com; /.test(jar.writes[jar.writes.length - 1]));

  var ru = storage({interoves_color_theme: 'light'});
  page('ru.interoves.com', jar, ru, clock);
  assert.strictEqual(ru.getItem('interoves_color_theme'), 'dark');
});

test('a removal reaches the other host', function () {
  var jar = cookieJar();
  var clock = clockAt(1765700000);
  var ru = storage();
  var ruPrefs = page('ru.interoves.com', jar, ru, clock);
  ruPrefs.setItem('interoves_color_theme', 'dark');
  var intl = storage();
  page('interoves.com', jar, intl, clock);
  assert.strictEqual(intl.getItem('interoves_color_theme'), 'dark');

  clock.ms += 5000;
  page('interoves.com', jar, intl, clock).removeItem('interoves_color_theme');
  page('ru.interoves.com', jar, ru, clock);
  assert.strictEqual(ru.getItem('interoves_color_theme'), null);
});

test('rules, 18+ and prompt marks are shared; other keys are not', function () {
  var jar = cookieJar();
  var clock = clockAt(1765700000);
  var prefs = page('interoves.com', jar, storage(), clock);
  prefs.setItem('section_rules_seen_42', '1');
  prefs.setItem('interoves_18plus_game_7', '1');
  prefs.setItem('interoves_signup_prompt_until', '1766304800000');
  prefs.setItem('interoves_club_archive_offer:5', JSON.stringify({state: 'later', until: 1}));
  prefs.setItem('interoves_ui_notices:anon', JSON.stringify(['stuck_nudge.off']));
  prefs.setItem('interoves_anon_migrate_separate:5:0b6f', '1');
  prefs.setItem('new_hide_solved', '1');
  prefs.setItem('interoves_anon_key', 'not-shared');
  prefs.setItem('interoves:raddle-offline:1', 'not-shared');
  prefs.setItem('section_rules_seen_', 'bare-prefix');

  var other = storage();
  page('ru.interoves.com', jar, other, clock);
  assert.deepStrictEqual(other.data, {
    section_rules_seen_42: '1',
    interoves_18plus_game_7: '1',
    interoves_signup_prompt_until: '1766304800000',
    'interoves_club_archive_offer:5': '{"state":"later","until":1}',
    'interoves_ui_notices:anon': '["stuck_nudge.off"]',
    'interoves_anon_migrate_separate:5:0b6f': '1',
    new_hide_solved: '1',
    interoves_prefs_seeded: '1',
  });
});

test('the cookie never plants keys off the list', function () {
  var jar = cookieJar();
  jar.values.interoves_prefs = 'interoves_anon_key!evil!0*section_rules_seen_1!1!0';
  var store = storage();
  page('ru.interoves.com', jar, store, clockAt(1765700000));
  assert.strictEqual(store.getItem('interoves_anon_key'), null);
  assert.strictEqual(store.getItem('section_rules_seen_1'), '1');
});

test('awkward values survive the cookie', function () {
  var jar = cookieJar();
  var clock = clockAt(1765700000);
  var value = 'a!b*c; d=e, "f" %g ёж ~(\')';
  page('interoves.com', jar, storage(), clock).setItem('interoves_ladder_tutorial_offer', value);
  assert.ok(/^[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*$/.test(jar.values.interoves_prefs), jar.values.interoves_prefs);
  var other = storage();
  page('ru.interoves.com', jar, other, clock);
  assert.strictEqual(other.getItem('interoves_ladder_tutorial_offer'), value);
});

test('values saved before the cookie are seeded once, and lose to real writes', function () {
  var jar = cookieJar();
  var clock = clockAt(1765700000);
  var ru = storage({interoves_color_theme: 'dark', section_rules_seen_3: '1'});
  page('ru.interoves.com', jar, ru, clock);

  var intl = storage({interoves_color_theme: 'light', section_rules_seen_9: '1'});
  page('interoves.com', jar, intl, clock);
  // ru seeded first, so its theme wins the tie; both hosts' rules marks merge.
  assert.strictEqual(intl.getItem('interoves_color_theme'), 'dark');
  assert.strictEqual(intl.getItem('section_rules_seen_3'), '1');
  page('ru.interoves.com', jar, ru, clock);
  assert.strictEqual(ru.getItem('section_rules_seen_9'), '1');

  // A real choice beats the seeded value.
  page('interoves.com', jar, intl, clock).setItem('interoves_color_theme', 'light');
  page('ru.interoves.com', jar, ru, clock);
  assert.strictEqual(ru.getItem('interoves_color_theme'), 'light');

  // Seeding happens once per host: a value written behind the API's back stays local.
  ru.setItem('section_rules_seen_77', '1');
  page('ru.interoves.com', jar, ru, clock);
  page('interoves.com', jar, intl, clock);
  assert.strictEqual(intl.getItem('section_rules_seen_77'), null);
});

test('a full cookie drops the oldest entries', function () {
  var jar = cookieJar();
  var clock = clockAt(1765700000);
  var prefs = page('interoves.com', jar, storage(), clock);
  for (var i = 0; i < 200; i++) {
    clock.ms += 1000;
    prefs.setItem('section_rules_seen_game_' + i, '1');
  }
  assert.ok(jar.values.interoves_prefs.length <= 3000);
  var other = storage();
  page('ru.interoves.com', jar, other, clock);
  assert.strictEqual(other.getItem('section_rules_seen_game_199'), '1');
  assert.strictEqual(other.getItem('section_rules_seen_game_0'), null);
});

test('a host outside interoves.com gets a host-only cookie', function () {
  var jar = cookieJar();
  page('localhost', jar, storage(), clockAt(1765700000)).setItem('interoves_color_theme', 'dark');
  assert.ok(jar.writes[0].indexOf('Domain=') < 0, jar.writes[0]);
});

test('no localStorage: setItem still records the cookie, sync does nothing', function () {
  var jar = cookieJar();
  var prefs = page('interoves.com', jar, null, clockAt(1765700000));
  prefs.setItem('interoves_color_theme', 'dark');
  assert.strictEqual(prefs.getItem('interoves_color_theme'), null);
  assert.ok(jar.values.interoves_prefs.indexOf('interoves_color_theme!dark!') === 0);
});

var failed = 0;
tests.forEach(function (entry) {
  try {
    entry[1]();
    console.log('ok   ' + entry[0]);
  } catch (err) {
    failed++;
    console.log('FAIL ' + entry[0] + '\n' + (err && err.stack || err));
  }
});
if (failed) process.exit(1);
console.log(tests.length + ' passed');
