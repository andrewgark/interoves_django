(function () {
  'use strict';
  var T = function (text) { return typeof window !== 'undefined' && window.interovesUi ? window.interovesUi.t(text) : text; };

  function russianCountNoun(count, one, few, many) {
    var value = Math.abs(Number(count) || 0);
    var lastTwo = value % 100;
    var last = value % 10;
    if (lastTwo >= 11 && lastTwo <= 14) return many;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
  }

  document.querySelectorAll('[data-results-progressive]').forEach(function (root) {
    var tbody = document.querySelector(root.getAttribute('data-results-tbody'));
    var button = root.querySelector('[data-results-load-more-button]');
    var status = root.querySelector('[data-results-load-more-status]');
    if (!tbody || !button) return;

    var nextPage = parseInt(root.getAttribute('data-next-page') || '0', 10) || 0;
    var total = parseInt(root.getAttribute('data-total') || '0', 10) || 0;
    var restoreTarget = 0;
    try {
      restoreTarget = parseInt(new URL(window.location.href).searchParams.get('loaded') || '0', 10) || 0;
    } catch (e) {}
    var loading = false;
    var loadError = false;
    var loadedMore = false;
    var snapshot = root.getAttribute('data-snapshot') || '';
    var snapshotView = root.getAttribute('data-snapshot-view') || '';
    var reloadRequired = false;

    function countRows() {
      return tbody.querySelectorAll('tr[data-result-row]').length;
    }

    // A live table can shift between requests (a new solver pushes everyone
    // down a place), so the next page may repeat a row already shown.
    function rowKeys() {
      var keys = {};
      tbody.querySelectorAll('tr[data-row-key]').forEach(function (row) {
        var key = row.getAttribute('data-row-key');
        if (key) keys[key] = true;
      });
      return keys;
    }

    function updateUrl(count) {
      try {
        var url = new URL(window.location.href);
        url.searchParams.set('loaded', String(count));
        url.searchParams.delete('page');
        url.searchParams.delete('partial');
        if (snapshot) url.searchParams.set('snapshot', snapshot);
        if (snapshotView) url.searchParams.set('snapshot_view', snapshotView);
        window.history.replaceState(window.history.state, '', url.toString());
      } catch (e) {}
    }

    function updateState() {
      var count = countRows();
      if (nextPage && count >= total) nextPage = 0;
      root.hidden = !loadedMore && !nextPage && !loadError;
      button.hidden = !nextPage && !loadError;
      if (!status) return;
      status.hidden = !loadedMore && !nextPage && !loadError;
      status.textContent = reloadRequired
        ? T('Версия таблицы больше не доступна. Обновите таблицу.')
        : loadError
        ? T('Не удалось загрузить следующую порцию.')
        : nextPage
          ? T('Загружено') + ' ' + count + ' ' + T('из') + ' ' + total
          : T('Загружены все') + ' ' + count + ' ' + russianCountNoun(
              count,
              root.getAttribute('data-subject-one') || 'результат',
              root.getAttribute('data-subject-few') || 'результата',
              root.getAttribute('data-subject-many') || 'результатов'
            );
    }

    async function loadNext() {
      if (loading || !nextPage) return;
      loading = true;
      loadError = false;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      root.setAttribute('aria-busy', 'true');
      button.textContent = T('Загрузка…');
      var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var timeoutId = controller ? window.setTimeout(function () { controller.abort(); }, 15000) : null;
      try {
        var url = new URL(window.location.href);
        url.searchParams.set('page', String(nextPage));
        url.searchParams.set('partial', '1');
        if (snapshot) url.searchParams.set('snapshot', snapshot);
        if (snapshotView) url.searchParams.set('snapshot_view', snapshotView);
        var fetchOptions = { credentials: 'same-origin' };
        if (controller) fetchOptions.signal = controller.signal;
        var response = await fetch(url.toString(), fetchOptions);
        if (response.status === 409 && response.headers.get('X-Results-Reload') === '1') {
          reloadRequired = true;
        }
        if (!response.ok) throw new Error('HTTP ' + response.status);
        var rowsBefore = countRows();
        var tmp = document.createElement('tbody');
        tmp.innerHTML = await response.text();
        var meta = tmp.querySelector('template[data-results-meta="1"]');
        if (!meta) throw new Error('Missing results metadata');
        if (snapshot && meta.getAttribute('data-snapshot') !== snapshot) {
          reloadRequired = true;
          throw new Error('Results version changed');
        }
        if (snapshotView && meta.getAttribute('data-snapshot-view') !== snapshotView) {
          reloadRequired = true;
          throw new Error('Results visibility changed');
        }
        nextPage = meta.getAttribute('data-has-next') === '1'
          ? (parseInt(meta.getAttribute('data-next-page') || '', 10) || 0) : 0;
        total = parseInt(meta.getAttribute('data-total') || total, 10) || total;
        var seen = rowKeys();
        Array.prototype.slice.call(tmp.children).forEach(function (node) {
          if (!node.tagName || node.tagName.toLowerCase() === 'template') return;
          var key = node.getAttribute('data-row-key');
          if (key && seen[key]) return;
          tbody.appendChild(node);
        });
        loadedMore = loadedMore || countRows() > rowsBefore;
        updateUrl(countRows());
      } catch (error) {
        loadError = true;
      } finally {
        if (timeoutId) window.clearTimeout(timeoutId);
        loading = false;
        button.disabled = false;
        button.removeAttribute('aria-busy');
        root.removeAttribute('aria-busy');
        button.textContent = reloadRequired ? T('Обновить таблицу') : loadError ? T('Повторить') : T('Загрузить ещё');
        updateState();
      }
    }

    button.addEventListener('click', function () {
      if (reloadRequired) {
        var url = new URL(window.location.href);
        ['snapshot', 'snapshot_view', 'loaded', 'page', 'partial'].forEach(function (key) { url.searchParams.delete(key); });
        window.location.assign(url.toString());
        return;
      }
      loadNext();
    });
    updateState();

    // Rebuild a previously loaded state after a refresh or a shared link.
    // This is opt-in via ?loaded=... and does not affect ordinary visits.
    if (restoreTarget > countRows()) {
      (async function () {
        while (nextPage && !loadError && countRows() < restoreTarget) await loadNext();
      })();
    }
  });
})();
