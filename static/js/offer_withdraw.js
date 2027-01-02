/*
 * «Отозвать» на страницах «Мои …»: отправленное предложение, которое редакторы
 * ещё не решили, снова черновик (games.club.offers.withdraw).
 *
 * window.InterovesOfferWithdraw(opts) → помощник одной страницы:
 *   opts.kind     — тип предложения, как в Бездне (ladder, salad, censorly…);
 *   opts.postJson — (url, body) → Promise с ответом { ok, offer };
 *   opts.onOffer  — (offer) → обновить строку списка;
 *   opts.question — как переспросить (необязательно).
 */
(function () {
  'use strict';

  var QUESTION = 'Отозвать предложение? Оно вернётся в черновики, редакторы его не увидят.';

  window.InterovesOfferWithdraw = function (opts) {
    var busy = false;

    function url(id) {
      return '/offers/' + encodeURIComponent(opts.kind) + '/' + id + '/withdraw/';
    }

    return {
      buttonHtml: function (o) {
        if (!o || o.status !== 'sent' || typeof o.id !== 'number') return '';
        return '<button type="button" class="new-btn new-btn--mini new-btn--ghost" data-offer-withdraw="' + o.id + '">Отозвать</button>';
      },
      // true — клик по «Отозвать», остальное страница обрабатывает сама.
      handleClick: function (e) {
        var btn = e.target.closest('[data-offer-withdraw]');
        if (!btn) return false;
        if (busy || !window.confirm(opts.question || QUESTION)) return true;
        busy = true;
        btn.disabled = true;
        opts.postJson(url(parseInt(btn.getAttribute('data-offer-withdraw'), 10)), {})
          .then(function (data) { opts.onOffer(data.offer); })
          .catch(function (err) {
            btn.disabled = false;
            window.alert(err.message || String(err));
          })
          .finally(function () { busy = false; });
        return true;
      }
    };
  };
})();
