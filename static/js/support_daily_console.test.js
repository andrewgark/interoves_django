'use strict';

var assert = require('assert');
var dc = require('./support_daily_console.js');

function row(number, extra) {
  return Object.assign({
    link_id: 100 + number,
    number: number,
    name: 'Лесенка #' + number,
    publish_date: '2026-11-' + String(number).padStart(2, '0'),
    is_published: false,
    is_today: false,
    is_deferred: false,
  }, extra || {});
}

var rows = [
  row(1, { is_published: true }),
  row(2, { is_published: true, is_today: true }),
  row(3),
  row(4),
  row(5, { is_deferred: true, publish_date: null }),
];

// Summary: one sentence, no « · » separators.
assert.strictEqual(
  dc.scheduleSummary(rows),
  'Всего 4, вышло 2, впереди 2, отложено 1. Сегодня №2.'
);
assert.strictEqual(
  dc.scheduleSummary(rows, 'эта неделя'),
  'Всего 4, вышло 2, впереди 2, отложено 1. Эта неделя №2.'
);
assert.strictEqual(dc.scheduleSummary([]), 'Всего 0, вышло 0, впереди 0.');

// Tabs: deferred rows only in «Отложенные», published newest first.
assert.deepStrictEqual(dc.rowsForTab(rows, 'schedule').map(function (r) { return r.number; }), [1, 2, 3, 4]);
assert.deepStrictEqual(dc.rowsForTab(rows, 'published').map(function (r) { return r.number; }), [2, 1]);
assert.deepStrictEqual(dc.rowsForTab(rows, 'future').map(function (r) { return r.number; }), [3, 4]);
assert.deepStrictEqual(dc.rowsForTab(rows, 'deferred').map(function (r) { return r.number; }), [5]);
assert.strictEqual(dc.lastPublished(rows), 2);

var ctx = { canReorder: true, hasEdit: true, canForbid: false, hooks: [] };

// A published row is locked: no move, defer or delete actions.
var published = dc.rowHtml(rows[0], ctx);
assert.ok(published.indexOf('is-locked') >= 0);
assert.ok(published.indexOf('data-dc-delete') < 0);
assert.ok(published.indexOf('data-dc-defer') < 0);
assert.ok(published.indexOf('draggable="false"') >= 0);
assert.ok(published.indexOf('>вышел<') >= 0);

// A future row moves, defers and deletes.
var future = dc.rowHtml(rows[2], ctx);
assert.ok(future.indexOf('draggable="true"') >= 0);
assert.ok(future.indexOf('data-schedule-jump="top"') >= 0);
assert.ok(future.indexOf('data-dc-defer="103"') >= 0);
assert.ok(future.indexOf('data-dc-delete="103"') >= 0);
assert.ok(future.indexOf('data-dc-forbid') < 0);
assert.ok(future.indexOf('>скоро<') >= 0);
assert.ok(future.indexOf(' · ') < 0);

// A deferred row has no date and no jumps; it can be restored.
var deferred = dc.rowHtml(rows[4], ctx);
assert.ok(deferred.indexOf('без даты') >= 0);
assert.ok(deferred.indexOf('data-schedule-jump') < 0);
assert.ok(deferred.indexOf('data-dc-restore="105"') >= 0);
assert.ok(deferred.indexOf('draggable="false"') >= 0);

// Forbid appears only where the game supports it; read-only tabs disable drag.
assert.ok(dc.rowHtml(rows[2], Object.assign({}, ctx, { canForbid: true })).indexOf('data-dc-forbid="103"') >= 0);
assert.ok(dc.rowHtml(rows[2], Object.assign({}, ctx, { canReorder: false })).indexOf('draggable="false"') >= 0);

// Game hooks add meta, flags, preview and actions; text is escaped by the hook.
var hooked = dc.rowHtml(row(3, { author: '<b>Аня</b>' }), Object.assign({}, ctx, {
  hooks: [
    { meta: function (r) { return [dc.esc(r.author), '7 сл.']; }, preview: function () { return 'КОТ → РОТ'; } },
    { flags: function () { return '<span class="support-flag">автор</span>'; }, actions: function () { return ''; } },
  ],
}));
assert.ok(hooked.indexOf('<span>&lt;b&gt;Аня&lt;/b&gt;</span>') >= 0);
assert.ok(hooked.indexOf('<span>7 сл.</span>') >= 0);
assert.ok(hooked.indexOf('КОТ → РОТ') >= 0);
assert.ok(hooked.indexOf('>автор<') >= 0);

// Site link falls back to play/preview URLs and is omitted when absent.
assert.ok(dc.rowHtml(row(3, { preview_url: '/preview/salad/3/' }), ctx).indexOf('href="/preview/salad/3/"') >= 0);
assert.ok(dc.rowHtml(row(3), ctx).indexOf('>сайт<') < 0);

assert.strictEqual(dc.resetSummary({ attempts: 2, chains: 1 }), 'Прогресс сброшен: посылок 2, цепочек 1.');
assert.strictEqual(dc.resetSummary(null), 'Прогресс сброшен.');

console.log('support_daily_console.test.js: ok');
