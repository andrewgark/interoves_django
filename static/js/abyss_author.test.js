'use strict';

// Бездна на страницах автора: какие подписи и кнопки получает строка предложения.
var assert = require('assert');

global.window = {};
require('./abyss_author.js');

function helper(enabled, calls) {
  return global.window.InterovesAbyssAuthor({
    enabled: enabled,
    urlTpl: '/abyss/my/ladder/0/publish/',
    postJson: function (url, body) {
      calls.push(url);
      return Promise.resolve({ ok: true, offer: { id: 7, status: 'draft' } });
    },
    onOffer: function (offer) { calls.push(offer); }
  });
}

var calls = [];
var on = helper(true, calls);
var off = helper(false, []);

var draft = { id: 7, status: 'draft', status_label: 'Черновик', can_edit: true, play_url: '/ladder/abc/' };
var idea = { id: 8, status: 'draft', status_label: 'Черновик', can_edit: true, kind: 'idea', play_url: '' };
// Принятое в ежедневные и возвращённое на доработку: правится, но в Бездну нельзя.
var acceptedDraft = { id: 10, status: 'draft', status_label: 'На доработке', can_edit: true, play_url: '/ladder/z/', production_number: 120 };
assert.strictEqual(on.canPublishDraft(acceptedDraft), false);
assert.strictEqual(on.canPublishDraft(draft), true);
assert.strictEqual(off.canPublishDraft(draft), false);
// Тип без черновиков (Цензурка) задаёт своё правило.
var censorly = global.window.InterovesAbyssAuthor({
  enabled: true, urlTpl: '/abyss/my/censorly/0/publish/', postJson: function () {}, onOffer: function () {},
  canPublish: function (o) { return o.status === 'sent' || o.status === 'rejected'; }
});
assert.strictEqual(censorly.canPublishDraft({ id: 3, status: 'rejected' }), true);
assert.strictEqual(censorly.canPublishDraft({ id: 3, status: 'accepted' }), false);
assert.ok(censorly.actionsHtml({ id: 3, status: 'sent' }).indexOf('data-abyss-action="publish"') !== -1);
var slot = { id: 'slot-3', status_label: 'Вышла', can_edit: false, kind: 'slot', play_url: '/ladder/x/' };

// Черновик можно выложить самому; идею и вышедший слот — нельзя.
assert.ok(on.actionsHtml(draft).indexOf('data-abyss-action="publish"') !== -1);
assert.strictEqual(on.actionsHtml(idea), '');
assert.strictEqual(on.actionsHtml(slot), '');
// До запуска Бездны (не staff) страницы выглядят как раньше.
assert.strictEqual(off.actionsHtml(draft), '');
assert.strictEqual(off.flag({ status: 'abyss', status_label: 'В Бездне', abyss: { status: 'pending', label: 'Ждёт проверки' } }), 'В Бездне');

function inAbyss(status, label, hint) {
  return { id: 9, status: 'abyss', status_label: 'В Бездне', can_edit: false, play_url: '/ladder/y/',
    abyss: { status: status, label: label, hint: hint || '' } };
}
var invited = inAbyss('invited', 'Можно в Бездну', 'В ежедневные не взяли');
assert.strictEqual(on.flag(invited), 'Можно в Бездну');
assert.ok(on.actionsHtml(invited).indexOf('data-abyss-action="accept"') !== -1);
assert.ok(on.actionsHtml(invited).indexOf('data-abyss-action="withdraw"') !== -1);
assert.ok(on.hintHtml(invited).indexOf('В ежедневные не взяли') !== -1);
// Вышедшее: как его принимают игроки и ссылка в Бездну.
var live = on.hintHtml(inAbyss('published', 'В Бездне', 'Решили: 3. Лайков <100%>.'));
assert.ok(live.indexOf('Решили: 3. Лайков &lt;100%&gt;.') !== -1);
assert.ok(live.indexOf('href="/abyss/"') !== -1);
assert.ok(on.actionsHtml(inAbyss('pending', 'Ждёт проверки')).indexOf('Не выкладывать') !== -1);
var published = inAbyss('published', 'В Бездне');
assert.ok(on.actionsHtml(published).indexOf('Убрать из Бездны') !== -1);
assert.ok(on.hintHtml(published).indexOf('href="/abyss/"') !== -1);
// С номером — ссылки на само задание и его таблицу результатов.
var numbered = inAbyss('published', 'В Бездне', 'Решили: 3.');
numbered.abyss.path = '/abyss/ladder/b-7/';
numbered.abyss.results_url = '/abyss/ladder/b-7/results/';
var numberedHint = on.hintHtml(numbered);
assert.ok(numberedHint.indexOf('href="/abyss/ladder/b-7/">Задание в Бездне</a>') !== -1);
assert.ok(numberedHint.indexOf('href="/abyss/ladder/b-7/results/">таблица результатов</a>') !== -1);
assert.strictEqual(numberedHint.indexOf('href="/abyss/"'), -1);

// Задание в Бездне с editable правится без автосохранения; без editable — нет.
var editableLive = inAbyss('published', 'В Бездне');
editableLive.abyss.editable = true;
assert.strictEqual(on.liveEdit(editableLive), true);
assert.strictEqual(on.editable(editableLive), true);
assert.deepStrictEqual(on.editorMode(editableLive), { canEdit: true, live: true, autosave: false, published: false });
// Вышло, но никто, кроме автора, не решал: ответ ещё правится.
editableLive.abyss.was_published = true;
assert.strictEqual(on.editorMode(editableLive).published, false);
editableLive.abyss.played = true;
assert.strictEqual(on.editorMode(editableLive).published, true);
assert.strictEqual(on.liveEdit(published), false);
assert.strictEqual(on.editable(published), false);
assert.deepStrictEqual(on.editorMode(draft), { canEdit: true, live: false, autosave: true, published: false });
// Снятое из Бездны — уже черновик: правится как черновик, а не «вживую»,
// но его решали, и это помнится (у Салатика не меняется сетка).
var withdrawnDraft = { id: 9, status: 'draft', can_edit: true, abyss: { status: 'withdrawn', editable: false, was_published: true, played: true } };
assert.strictEqual(on.liveEdit(withdrawnDraft), false);
assert.deepStrictEqual(on.editorMode(withdrawnDraft), { canEdit: true, live: false, autosave: true, published: true });
// До запуска Бездны (не staff) — как раньше.
assert.strictEqual(off.editable(editableLive), false);

// Форма задания в Бездне: без правок не отправляется, закрыть с правками — переспросив.
assert.strictEqual(on.liveGuard(draft, function () { return {}; }), null);
var form = { theme: 'Буквы' };
var guardCalls = [];
var guarded = global.window.InterovesAbyssAuthor({
  enabled: true, urlTpl: '/abyss/my/salad/0/publish/',
  postJson: function (url, body) {
    guardCalls.push([url, body]);
    return Promise.resolve({ ok: true, offer: { id: 9, status: 'abyss' } });
  },
  onOffer: function (offer) { guardCalls.push(offer); }
}).liveGuard(editableLive, function () { return { theme: form.theme }; });
var guardChecks = guarded.save('/create_salad/9/').then(function (offer) {
  assert.strictEqual(offer, null);
  assert.strictEqual(guardCalls.length, 0);
  assert.strictEqual(guarded.mayClose(), true);
  form.theme = 'Новые буквы';
  assert.strictEqual(guarded.dirty(), true);
  global.window.confirm = function () { return false; };
  assert.strictEqual(guarded.mayClose(), false);
  return guarded.save('/create_salad/9/');
}).then(function (offer) {
  assert.strictEqual(offer.id, 9);
  assert.deepStrictEqual(guardCalls[0], ['/create_salad/9/', { theme: 'Новые буквы' }]);
  // Сохранённое — уже не правка.
  assert.strictEqual(guarded.dirty(), false);
  assert.strictEqual(guarded.mayClose(), true);
});

// Согласие показываем, только пока задание ждёт решения по ежедневным.
var fallback = { id: 10, status: 'sent', status_label: 'Отправлена', abyss: { status: 'fallback', label: '', hint: 'Если не возьмут' } };
assert.strictEqual(on.flag(fallback), 'Отправлена');
assert.ok(on.hintHtml(fallback).indexOf('Если не возьмут') !== -1);
fallback.status = 'accepted';
assert.strictEqual(on.hintHtml(fallback), '');

// Подписи экранируются.
var nasty = inAbyss('invited', 'x', '<b>');
assert.ok(on.hintHtml(nasty).indexOf('&lt;b&gt;') !== -1);

// Без Бездны отправка — обычный confirm, тело пустое.
guardChecks.then(function () {
  global.window.confirm = function () { return true; };
  return off.confirmSend('?');
}).then(function (body) {
  assert.deepStrictEqual(body, {});
  global.window.confirm = function () { return false; };
  return off.confirmSend('?');
}).then(function (body) {
  assert.strictEqual(body, null);
  // Кнопка в строке: подтверждение, POST на URL действия, строка обновляется.
  global.window.confirm = function () { return true; };
  var button = { getAttribute: function (name) { return name === 'data-abyss-id' ? '9' : 'withdraw'; } };
  var handled = on.handleClick({ target: { closest: function () { return button; } } });
  assert.strictEqual(handled, true);
  assert.strictEqual(on.handleClick({ target: { closest: function () { return null; } } }), false);
  return new Promise(function (resolve) { setTimeout(resolve, 0); });
}).then(function () {
  assert.strictEqual(calls[0], '/abyss/my/ladder/9/withdraw/');
  assert.strictEqual(calls[1].id, 7);
  console.log('abyss_author.test.js: ok');
}).catch(function (err) {
  console.error(err);
  process.exit(1);
});
