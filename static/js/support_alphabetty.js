/* Support console: Алфавитки (see support_daily_console.js). */
(function () {
  'use strict';

  var DC = window.SupportDailyConsole;
  var esc = DC.esc;
  var $ = function (id) { return document.getElementById(id); };
  var editor;
  var banned;

  var dc = DC.mount({
    emptyHint: 'Нажмите «Нагенерить» или «+ В конец».',
    item: {
      preview: function (row) { return esc(row.word || ''); },
    },
    onEdit: function (linkId, trigger, item) { editor.open(linkId, trigger, item); },
    onBanned: function (list) { banned.set(list); },
  });
  editor = DC.mountEditor(dc, {
    initialFocus: '#dc-edit-word',
    fill: function (item) { $('dc-edit-word').value = item.word || ''; },
    read: function () { return { word: $('dc-edit-word').value }; },
  });
  DC.mountOffers(dc, {
    noun: 'Алфавитку',
    modalTitle: function () { return 'Алфавитка автора'; },
    title: function (offer) { return esc(offer.word || 'Алфавитка'); },
    fill: function (offer) { $('dc-offer-word').value = offer.word || ''; },
    read: function () { return { word: $('dc-offer-word').value }; },
  });
  banned = DC.mountBanned(dc, {
    label: function (item) { return item.word; },
    unbanBody: function (item) { return { word: item.word }; },
  });
})();
