'use strict';

(function (root) {
  function T(text) {
    var ui = root && root.interovesUi;
    return ui && ui.t ? ui.t(text) : text;
  }
  var COPY_TEXT_LABEL = T('Скопировать результат');
  var COPY_TEXT_DONE = T('Результат скопирован');
  var COPY_IMAGE_LABEL = T('Скопировать картинку');
  var COPY_IMAGE_DONE = T('Картинка скопирована');
  var SHARE_LABEL = T('Поделиться');
  var IMAGE_COPY_UNSUPPORTED = T('Этот браузер не умеет копировать картинки');
  var IMAGE_COPY_FAILED = T('Не удалось скопировать картинку');
  var SHARE_FAILED = T('Не удалось поделиться');
  var SHARE_UNAVAILABLE = T('Не удалось поделиться — результат скопирован текстом');
  var STATUS_HIDE_MS = 1800;

  function shareCardApi() {
    return root.DailyShareCard || globalThis.DailyShareCard;
  }

  function analytics() {
    return root.interovesAnalytics || (root.window && root.window.interovesAnalytics) || null;
  }

  function track(goal, params) {
    var helper = analytics();
    if (!helper) return;
    try {
      if (typeof helper.trackYandexGoalOnce === 'function') {
        helper.trackYandexGoalOnce(goal + ':' + Date.now() + ':' + Math.random(), goal, params || {});
        return;
      }
      if (typeof helper.trackYandexGoal === 'function') {
        helper.trackYandexGoal(goal, params || {});
      }
    } catch (err) {}
  }

  function analyticsParams(block) {
    var payload = readPayload(block) || {};
    var params = {};
    if (payload.game_kind || payload.kind) params.game_kind = payload.game_kind || payload.kind;
    if (payload.number) params.daily_number = String(payload.number);
    if (payload.locale) params.locale = payload.locale;
    return params;
  }

  // «⚡ Быстрее всех!»-style lines the statistics attach after a solve. Game
  // scripts re-render the result text, so they are merged in on every read.
  function achievementLines(block) {
    var raw = block && block.getAttribute('data-share-achievements');
    if (!raw) return [];
    try {
      var list = JSON.parse(raw);
      return Array.isArray(list) ? list.filter(function (line) { return typeof line === 'string' && line; }) : [];
    } catch (err) {
      return [];
    }
  }

  function withAchievements(lines, achievements) {
    var out = lines.slice();
    var missing = achievements.filter(function (line) { return out.indexOf(line) === -1; });
    if (!missing.length) return out;
    var at = out.length && /^🔗/.test(out[out.length - 1]) ? out.length - 1 : out.length;
    Array.prototype.splice.apply(out, [at, 0].concat(missing));
    return out;
  }

  function readPayload(block) {
    if (!block) return null;
    var raw = block.getAttribute('data-share-card');
    if (!raw) return null;
    try {
      var payload = JSON.parse(raw);
      var achievements = achievementLines(block);
      if (payload && achievements.length) payload.achievements = achievements;
      return payload;
    } catch (err) {
      return null;
    }
  }

  function shareTextFromBlock(block) {
    var el = block && block.querySelector('[data-raddle-share-text]');
    if (!el) return '';
    var lines = [];
    var nodes = el.querySelectorAll('div');
    var i;
    for (i = 0; i < nodes.length; i += 1) {
      var t = (nodes[i].textContent || '').replace(/\s+$/g, '').replace(/^\s+/, '');
      if (t) lines.push(t);
    }
    if (!lines.length) {
      var text = ((el.innerText || el.textContent || '') + '').trim();
      lines = text ? text.split('\n') : [];
    }
    return withAchievements(lines, achievementLines(block)).join('\n');
  }

  function renderAchievements(block) {
    var el = block && block.querySelector('[data-raddle-share-text]');
    if (!el || typeof document === 'undefined') return;
    var link = el.querySelector('.new-raddle-result__link');
    // A cleared or not yet rendered result gets no orphaned achievement lines.
    var achievements = link ? achievementLines(block) : [];
    var present = Array.prototype.map.call(
      el.querySelectorAll('.new-raddle-result__achievement'),
      function (node) { return node.textContent; }
    );
    if (present.join('\n') === achievements.join('\n')) return;
    Array.prototype.forEach.call(el.querySelectorAll('.new-raddle-result__achievement'), function (node) {
      node.parentNode.removeChild(node);
    });
    achievements.forEach(function (line) {
      var div = document.createElement('div');
      div.className = 'new-raddle-result__achievement';
      div.textContent = line;
      el.insertBefore(div, link);
    });
  }

  function setAchievements(block, lines) {
    if (!block) return;
    if (lines && lines.length) block.setAttribute('data-share-achievements', JSON.stringify(lines));
    else block.removeAttribute('data-share-achievements');
    renderAchievements(block);
    var el = block.querySelector('[data-raddle-share-text]');
    var Observer = root.MutationObserver;
    if (el && Observer && !el.__achievementObserver) {
      el.__achievementObserver = new Observer(function () { renderAchievements(block); });
      el.__achievementObserver.observe(el, { childList: true });
    }
  }

  function setStatus(block, message) {
    var live = block && block.querySelector('[data-share-status]');
    if (!live) return;
    if (live._statusTimer) {
      clearTimeout(live._statusTimer);
      live._statusTimer = 0;
    }
    live.textContent = message || '';
    live.hidden = !message;
    if (message) {
      live._statusTimer = setTimeout(function () {
        live.textContent = '';
        live.hidden = true;
        live._statusTimer = 0;
      }, STATUS_HIDE_MS);
    }
  }

  function flashButton(btn, doneLabel, restoreLabel) {
    if (!btn) return;
    var original = restoreLabel || btn.getAttribute('aria-label') || '';
    btn.classList.add('is-copied');
    if (doneLabel) {
      btn.setAttribute('aria-label', doneLabel);
      btn.setAttribute('data-tooltip', doneLabel);
    }
    setTimeout(function () {
      btn.classList.remove('is-copied');
      if (original) {
        btn.setAttribute('aria-label', original);
        btn.setAttribute('data-tooltip', original);
      }
    }, 1600);
  }

  function fallbackCopyText(text) {
    if (typeof document === 'undefined') return false;
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      // Focusing an absolutely positioned textarea at the top of the page
      // makes browsers scroll the result back to the beginning when the
      // Clipboard API is unavailable (notably in some Yandex Browser modes).
      ta.style.position = 'fixed';
      ta.style.top = '-1000px';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      var scrollX = root.pageXOffset || 0;
      var scrollY = root.pageYOffset || 0;
      try {
        ta.focus({ preventScroll: true });
      } catch (focusErr) {
        ta.focus();
      }
      // Older browsers ignore the focus option. Restore the exact position
      // after focus there as a second line of defense.
      if (typeof root.scrollTo === 'function') root.scrollTo(scrollX, scrollY);
      ta.select();
      ta.setSelectionRange(0, ta.value.length);
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return !!ok;
    } catch (err) {
      return false;
    }
  }

  function copyTextToClipboard(text) {
    var nav = root.navigator || (root.window && root.window.navigator);

    // execCommand is synchronous and therefore keeps the user activation from
    // the button click.  This matters in Yandex Browser when Clipboard API is
    // unavailable (or the page is not considered a secure context).
    if (fallbackCopyText(text)) return Promise.resolve();

    if (nav && nav.clipboard && typeof nav.clipboard.writeText === 'function') {
      return nav.clipboard.writeText(text).catch(function () {
        if (!fallbackCopyText(text)) throw new Error('copy-text-failed');
      });
    }
    return new Promise(function (resolve, reject) {
      if (fallbackCopyText(text)) resolve();
      else reject(new Error('copy-text-failed'));
    });
  }

  function canWriteClipboardImage(nav) {
    var ClipboardItemCtor = root.ClipboardItem || (root.window && root.window.ClipboardItem);
    return !!(
      nav &&
      nav.clipboard &&
      typeof nav.clipboard.write === 'function' &&
      typeof ClipboardItemCtor === 'function'
    );
  }

  function writePngToClipboard(blob) {
    var nav = root.navigator || (root.window && root.window.navigator);
    if (!canWriteClipboardImage(nav)) {
      return Promise.reject(Object.assign(new Error('clipboard-image-unsupported'), { code: 'unsupported' }));
    }
    var item;
    var ClipboardItemCtor = root.ClipboardItem || (root.window && root.window.ClipboardItem);
    try {
      item = new ClipboardItemCtor({ 'image/png': blob });
    } catch (err) {
      try {
        item = new ClipboardItemCtor({ 'image/png': Promise.resolve(blob) });
      } catch (err2) {
        return Promise.reject(Object.assign(err2, { code: 'unsupported' }));
      }
    }
    return nav.clipboard.write([item]);
  }

  function fallbackCopyImage(blob) {
    var doc = root.document || (root.window && root.window.document);
    var FileReaderCtor = root.FileReader || (root.window && root.window.FileReader);
    if (!doc || !doc.body || typeof FileReaderCtor !== 'function') {
      return Promise.reject(new Error('copy-image-failed'));
    }
    return new Promise(function (resolve, reject) {
      var reader = new FileReaderCtor();
      reader.onerror = function () { reject(new Error('copy-image-failed')); };
      reader.onload = function () {
        var holder;
        try {
          holder = doc.createElement('div');
          holder.contentEditable = 'true';
          holder.style.position = 'fixed';
          holder.style.left = '-9999px';
          holder.style.top = '0';
          var image = doc.createElement('img');
          image.src = reader.result;
          image.alt = '';
          holder.appendChild(image);
          doc.body.appendChild(holder);
          var copied = false;
          function copyLoadedImage() {
            if (copied) return;
            copied = true;
            try {
              var range = doc.createRange();
              range.selectNode(image);
              var selection = (root.getSelection && root.getSelection()) ||
                (doc.getSelection && doc.getSelection());
              if (!selection) throw new Error('copy-image-failed');
              selection.removeAllRanges();
              selection.addRange(range);
              holder.focus();
              if (!doc.execCommand('copy')) throw new Error('copy-image-failed');
              doc.body.removeChild(holder);
              resolve();
            } catch (copyErr) {
              if (holder && holder.parentNode) holder.parentNode.removeChild(holder);
              reject(copyErr);
            }
          }
          image.onload = copyLoadedImage;
          image.onerror = function () {
            if (holder && holder.parentNode) holder.parentNode.removeChild(holder);
            reject(new Error('copy-image-failed'));
          };
          if (image.complete) copyLoadedImage();
        } catch (err) {
          if (holder && holder.parentNode) holder.parentNode.removeChild(holder);
          reject(err);
        }
      };
      reader.readAsDataURL(blob);
    });
  }

  function pngFileFromBlob(blob, filename) {
    var FileCtor = root.File || (root.window && root.window.File);
    var name = filename || 'interoves-result.png';
    if (typeof FileCtor === 'function') {
      return new FileCtor([blob], name, { type: 'image/png' });
    }
    blob.name = name;
    blob.type = blob.type || 'image/png';
    return blob;
  }

  function canShareFiles(nav, files) {
    if (!nav || typeof nav.canShare !== 'function') return false;
    try {
      return !!nav.canShare({ files: files });
    } catch (err) {
      return false;
    }
  }

  function isAbortError(err) {
    if (!err) return false;
    var name = err.name || '';
    return name === 'AbortError' || name === 'AbortError'.toLowerCase();
  }

  function getPngBlob(block) {
    var payload = readPayload(block);
    var api = shareCardApi();
    if (!payload || !api || typeof api.renderShareCardPng !== 'function') {
      return Promise.reject(new Error('renderer-unavailable'));
    }
    return api.renderShareCardPng(payload);
  }

  function copyShareText(block, btn) {
    var text = shareTextFromBlock(block);
    if (!text) return Promise.resolve();
    track('result_text_copy', analyticsParams(block));
    return copyTextToClipboard(text).then(function () {
      setStatus(block, COPY_TEXT_DONE);
      flashButton(btn, COPY_TEXT_DONE, COPY_TEXT_LABEL);
    }).catch(function () {
      setStatus(block, T('Не удалось скопировать результат'));
    });
  }

  function copyShareImage(block, btn) {
    track('result_image_copy', analyticsParams(block));
    var nav = root.navigator || (root.window && root.window.navigator);
    if (!canWriteClipboardImage(nav)) {
      setStatus(block, IMAGE_COPY_UNSUPPORTED);
      return Promise.resolve();
    }
    return getPngBlob(block).then(function (blob) {
      return writePngToClipboard(blob).catch(function () {
        return fallbackCopyImage(blob);
      });
    }).then(function () {
      setStatus(block, COPY_IMAGE_DONE);
      flashButton(btn, COPY_IMAGE_DONE, COPY_IMAGE_LABEL);
    }).catch(function (err) {
      if (err && err.code === 'unsupported') {
        setStatus(block, IMAGE_COPY_UNSUPPORTED);
        return;
      }
      setStatus(block, IMAGE_COPY_FAILED);
    });
  }

  function shareNative(block, btn) {
    var params = analyticsParams(block);
    track('result_share_click', params);
    var nav = root.navigator || (root.window && root.window.navigator);
    var text = shareTextFromBlock(block);
    var payload = readPayload(block) || {};
    var title = payload.headline || payload.title || SHARE_LABEL;

    function shareTextOnly() {
      if (nav && typeof nav.share === 'function') {
        return Promise.resolve(nav.share({ title: title, text: text })).then(function () {
          track('result_share_success', params);
          setStatus(block, SHARE_LABEL);
        });
      }
      return copyTextToClipboard(text).then(function () {
        setStatus(block, SHARE_UNAVAILABLE);
        flashButton(btn, SHARE_UNAVAILABLE, SHARE_LABEL);
      });
    }

    return getPngBlob(block).then(function (blob) {
      var file = pngFileFromBlob(blob, payload.filename || 'interoves-result.png');
      var files = [file];
      if (nav && typeof nav.share === 'function' && canShareFiles(nav, files)) {
        return Promise.resolve(nav.share({ files: files, title: title, text: text })).then(function () {
          track('result_share_success', params);
          setStatus(block, SHARE_LABEL);
        });
      }
      return shareTextOnly();
    }).catch(function (err) {
      if (isAbortError(err)) {
        track('result_share_cancel', params);
        return;
      }
      if (nav && typeof nav.share === 'function') {
        return shareTextOnly().catch(function (err2) {
          if (isAbortError(err2)) {
            track('result_share_cancel', params);
            return;
          }
          track('result_share_error', params);
          setStatus(block, SHARE_FAILED);
        });
      }
      track('result_share_error', params);
      setStatus(block, SHARE_FAILED);
    });
  }

  function closestBlock(target) {
    if (!target || typeof target.closest !== 'function') return null;
    return target.closest('[data-raddle-result]');
  }

  function onClick(event) {
    var target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    var copyTextBtn = target.closest('[data-share-copy-text], .new-raddle-result__copy');
    var copyImageBtn = target.closest('[data-share-copy-image]');
    var shareBtn = target.closest('[data-share-native]');
    if (!copyTextBtn && !copyImageBtn && !shareBtn) return;
    var block = closestBlock(target);
    if (!block) return;
    event.preventDefault();
    var run;
    if (copyImageBtn) run = copyShareImage(block, copyImageBtn);
    else if (shareBtn) run = shareNative(block, shareBtn);
    else run = copyShareText(block, copyTextBtn);
    Promise.resolve(run).catch(function () {});
  }

  function bind(doc) {
    var target = doc || (typeof document !== 'undefined' ? document : null);
    if (!target || typeof target.addEventListener !== 'function') return;
    if (target.__dailyShareBound) return;
    target.__dailyShareBound = true;
    target.addEventListener('click', onClick);
  }

  var api = {
    COPY_TEXT_LABEL: COPY_TEXT_LABEL,
    COPY_TEXT_DONE: COPY_TEXT_DONE,
    COPY_IMAGE_LABEL: COPY_IMAGE_LABEL,
    COPY_IMAGE_DONE: COPY_IMAGE_DONE,
    bind: bind,
    copyShareText: copyShareText,
    copyShareImage: copyShareImage,
    shareNative: shareNative,
    shareTextFromBlock: shareTextFromBlock,
    readPayload: readPayload,
    setAchievements: setAchievements,
    isAbortError: isAbortError,
    canShareFiles: canShareFiles,
    canWriteClipboardImage: canWriteClipboardImage,
    copyTextToClipboard: copyTextToClipboard,
    writePngToClipboard: writePngToClipboard,
    fallbackCopyImage: fallbackCopyImage,
    pngFileFromBlob: pngFileFromBlob,
    onClick: onClick,
  };

  root.DailyShareActions = api;
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () { bind(document); });
    } else {
      bind(document);
    }
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
