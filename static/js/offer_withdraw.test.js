'use strict';

// «Отозвать» на страницах «Мои …»: кнопка только у отправленного, POST на общий адрес.
var assert = require('assert');

global.window = {};
require('./offer_withdraw.js');

var calls = [];
var updated = [];
var withdraw = global.window.InterovesOfferWithdraw({
  kind: 'censorly',
  postJson: function (url, body) {
    calls.push(url, body);
    return Promise.resolve({ ok: true, offer: { id: 4, status: 'draft' } });
  },
  onOffer: function (offer) { updated.push(offer); }
});

assert.ok(withdraw.buttonHtml({ id: 4, status: 'sent' }).indexOf('data-offer-withdraw="4"') !== -1);
assert.strictEqual(withdraw.buttonHtml({ id: 4, status: 'draft' }), '');
assert.strictEqual(withdraw.buttonHtml({ id: 'slot-1', status: 'sent' }), '');

function click(button) {
  return withdraw.handleClick({ target: { closest: function () { return button; } } });
}
var button = { disabled: false, getAttribute: function () { return '4'; } };

// Передумал в окне подтверждения: клик обработан, запроса нет.
global.window.confirm = function () { return false; };
assert.strictEqual(click(button), true);
assert.strictEqual(calls.length, 0);
assert.strictEqual(click(null), false);

global.window.confirm = function () { return true; };
assert.strictEqual(click(button), true);
new Promise(function (resolve) { setTimeout(resolve, 0); }).then(function () {
  assert.deepStrictEqual(calls, ['/offers/censorly/4/withdraw/', {}]);
  assert.deepStrictEqual(updated, [{ id: 4, status: 'draft' }]);
  console.log('offer_withdraw.test.js: ok');
}).catch(function (err) {
  console.error(err);
  process.exit(1);
});
