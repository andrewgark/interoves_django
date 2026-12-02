/*
 * Fallback for the HTML `popover` attribute in browsers that lack it
 * (Safari before 17, i.e. iOS 16 and older).
 *
 * Without it the browser ignores `popover`, so the attempts list renders as a
 * plain always-visible block: its close button does nothing, and the
 * positioned game content after it paints on top. This covers what the site
 * uses: popovertarget buttons (toggle/show/hide), showPopover/hidePopover/
 * togglePopover, beforetoggle/toggle events with newState, light dismiss by
 * an outside click or Escape, and `matches(':popover-open')`.
 *
 * Open state is the `is-popover-open` class; new.css hides closed popovers
 * and raises open ones under html.no-native-popover. There is no top layer:
 * an open popover stays inside its ancestors' stacking context (the task
 * card), so it covers the game but not the sticky site header.
 */
(function () {
  'use strict';
  if (typeof HTMLElement === 'undefined') return;
  if (Object.prototype.hasOwnProperty.call(HTMLElement.prototype, 'popover')) return;

  var OPEN_CLASS = 'is-popover-open';
  document.documentElement.classList.add('no-native-popover');

  function isPopover(el) {
    return !!(el && el.nodeType === 1 && el.hasAttribute('popover'));
  }
  function isOpen(el) {
    return el.classList.contains(OPEN_CLASS);
  }
  function isAuto(el) {
    var kind = (el.getAttribute('popover') || '').toLowerCase();
    return kind === '' || kind === 'auto';
  }
  function makeEvent(type, oldState, newState) {
    var cancelable = type === 'beforetoggle' && newState === 'open';
    var ev;
    try {
      ev = new Event(type, { cancelable: cancelable });
    } catch (err) {
      ev = document.createEvent('Event');
      ev.initEvent(type, false, cancelable);
    }
    ev.oldState = oldState;
    ev.newState = newState;
    return ev;
  }

  function show(el) {
    if (!isPopover(el) || isOpen(el)) return;
    if (isAuto(el)) closeAutoOutside(el);
    if (!el.dispatchEvent(makeEvent('beforetoggle', 'closed', 'open'))) return;
    el.classList.add(OPEN_CLASS);
    el.dispatchEvent(makeEvent('toggle', 'closed', 'open'));
  }
  function hide(el) {
    if (!isPopover(el) || !isOpen(el)) return;
    el.dispatchEvent(makeEvent('beforetoggle', 'open', 'closed'));
    el.classList.remove(OPEN_CLASS);
    el.dispatchEvent(makeEvent('toggle', 'open', 'closed'));
  }
  function toggle(el, force) {
    var want = typeof force === 'boolean' ? force : !isOpen(el);
    if (want) show(el); else hide(el);
    return isOpen(el);
  }
  // Close open auto popovers that do not contain `keep` (an element or null).
  function closeAutoOutside(keep) {
    var open = document.querySelectorAll('[popover].' + OPEN_CLASS);
    for (var i = 0; i < open.length; i++) {
      var el = open[i];
      if (!isAuto(el)) continue;
      if (keep && el.contains(keep)) continue;
      hide(el);
    }
  }

  HTMLElement.prototype.showPopover = function () { show(this); };
  HTMLElement.prototype.hidePopover = function () { hide(this); };
  HTMLElement.prototype.togglePopover = function (force) { return toggle(this, force); };

  // Older Safari throws on the unknown pseudo-class; map it to the class.
  var nativeMatches = Element.prototype.matches;
  if (nativeMatches) {
    Element.prototype.matches = function (selector) {
      if (typeof selector === 'string' && selector.indexOf(':popover-open') !== -1) {
        selector = selector.split(':popover-open').join('.' + OPEN_CLASS);
      }
      return nativeMatches.call(this, selector);
    };
  }

  function elementOf(node) {
    if (!node) return null;
    return node.nodeType === 1 ? node : node.parentElement;
  }

  document.addEventListener('click', function (e) {
    var target = elementOf(e.target);
    var invoker = target && target.closest('[popovertarget]');
    if (!invoker || invoker.disabled) return;
    var pop = document.getElementById(invoker.getAttribute('popovertarget'));
    if (!isPopover(pop)) return;
    var action = (invoker.getAttribute('popovertargetaction') || 'toggle').toLowerCase();
    if (action === 'show') show(pop);
    else if (action === 'hide') hide(pop);
    else toggle(pop);
  }, true);

  // Light dismiss, as native: pointerdown and pointerup on the same element.
  // Not on click: iOS Safari sends no click to document for a tap on a plain
  // element. A scroll ends in pointercancel, so it does not close anything.
  // Invokers are left to the click handler, or a tap would close and reopen.
  var downTarget = null;
  document.addEventListener('pointerdown', function (e) {
    downTarget = elementOf(e.target);
  }, true);
  document.addEventListener('pointercancel', function () {
    downTarget = null;
  }, true);
  document.addEventListener('pointerup', function (e) {
    var target = elementOf(e.target);
    var same = target && target === downTarget;
    downTarget = null;
    if (!same || target.closest('[popovertarget]')) return;
    closeAutoOutside(target.closest('[popover]') ? target : null);
  }, true);

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' || e.key === 'Esc') closeAutoOutside(null);
  });
})();
