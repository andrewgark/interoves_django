'use strict';

/*
 * Tooltips for [data-tooltip] elements, on hover, keyboard focus and touch.
 *
 * Mouse and keyboard: below the element, centred. Touch: above it and
 * shifted left, so the finger that tapped does not cover it, and it stays
 * up after the finger lifts, long enough to read. Either way it flips to the
 * other side when there is no room and is kept inside the visible area: the
 * visual viewport, so a pinch-zoomed page does not push it off screen.
 */
(function (root) {
  var MARGIN = 8;
  var GAP = 10;
  var TOUCH_GAP = 14;
  // Share of the tooltip left of the element's centre when tapped.
  var TOUCH_LEFT_SHARE = 0.7;
  var ARROW_INSET = 12;

  /*
   * anchor: the element's rect; tip: {width, height}; view: the visible
   * rect {left, top, right, bottom}; touch: placement for a tap.
   * Returns {left, top, side: 'top'|'bottom'|'over', arrowX} in the same coordinates,
   * arrowX relative to the tooltip's left edge.
   */
  function computePlacement(anchor, tip, view, touch) {
    var gap = touch ? TOUCH_GAP : GAP;
    var minLeft = view.left + MARGIN;
    var maxRight = view.right - MARGIN;
    var minTop = view.top + MARGIN;
    var maxBottom = view.bottom - MARGIN;
    var spaceAbove = anchor.top - gap - minTop;
    var spaceBelow = maxBottom - (anchor.bottom + gap);
    var preferTop = !!touch;
    var side;
    if (preferTop) {
      side = tip.height <= spaceAbove || spaceAbove >= spaceBelow ? 'top' : 'bottom';
    } else {
      side = tip.height <= spaceBelow || spaceBelow >= spaceAbove ? 'bottom' : 'top';
    }
    var top = side === 'top' ? anchor.top - gap - tip.height : anchor.bottom + gap;
    // Neither side fits: keep it on screen even if it covers the element,
    // and then without an arrow.
    var clamped = Math.max(minTop, Math.min(top, maxBottom - tip.height));
    if (clamped !== top && clamped < anchor.bottom && clamped + tip.height > anchor.top) side = 'over';
    top = clamped;

    var centre = anchor.left + (anchor.right - anchor.left) / 2;
    var left = centre - tip.width * (touch ? TOUCH_LEFT_SHARE : 0.5);
    // A tooltip wider than the view starts at its left edge.
    left = Math.max(minLeft, Math.min(left, maxRight - tip.width));

    var arrowX = centre - left;
    var arrowMin = Math.min(ARROW_INSET, tip.width / 2);
    arrowX = Math.max(arrowMin, Math.min(arrowX, tip.width - arrowMin));
    return { left: left, top: top, side: side, arrowX: arrowX };
  }

  // How long a tapped tooltip stays up: time to read it, within bounds.
  function touchHoldMs(text) {
    var ms = 1500 + 60 * String(text || '').length;
    return Math.max(2500, Math.min(ms, 8000));
  }

  root.InterovesTooltips = { computePlacement: computePlacement, touchHoldMs: touchHoldMs };

  if (typeof document === 'undefined' || !document.addEventListener) return;

  var activeElement = null;
  var activeTouch = false;
  var tooltip = null;
  var hideTimer = null;
  var addedDescription = false;
  var INTERACTIVE = 'a[href], button, input, select, textarea, summary, label, [role="button"], [role="link"]';

  function ensureTooltip() {
    if (tooltip) return tooltip;
    tooltip = document.createElement('div');
    tooltip.className = 'new-floating-tooltip';
    tooltip.setAttribute('role', 'tooltip');
    tooltip.hidden = true;
    document.body.appendChild(tooltip);
    return tooltip;
  }

  function getTarget(event) {
    var target = event.target;
    if (target && target.nodeType !== 1) target = target.parentElement;
    return target && target.closest ? target.closest('[data-tooltip]') : null;
  }

  // The visible area in the coordinates of getBoundingClientRect and of
  // position: fixed (the layout viewport), without scrollbars.
  function visibleRect() {
    var vv = window.visualViewport;
    if (vv && vv.width && vv.height) {
      return {
        left: vv.offsetLeft,
        top: vv.offsetTop,
        right: vv.offsetLeft + vv.width,
        bottom: vv.offsetTop + vv.height,
      };
    }
    var doc = document.documentElement;
    return {
      left: 0,
      top: 0,
      right: doc.clientWidth || window.innerWidth,
      bottom: doc.clientHeight || window.innerHeight,
    };
  }

  function positionTooltip(element) {
    var tip = ensureTooltip();
    var view = visibleRect();
    var maxWidth = Math.max(0, Math.floor(view.right - view.left - 2 * MARGIN));
    tip.style.maxWidth = 'min(26rem, ' + maxWidth + 'px)';
    var place = computePlacement(
      element.getBoundingClientRect(),
      { width: tip.offsetWidth, height: tip.offsetHeight },
      view,
      activeTouch
    );
    tip.style.left = Math.round(place.left) + 'px';
    tip.style.top = Math.round(place.top) + 'px';
    tip.style.setProperty('--tooltip-arrow-x', Math.round(place.arrowX) + 'px');
    tip.setAttribute('data-side', place.side);
  }

  function show(element, touch) {
    var text = (element.getAttribute('data-tooltip') || '').trim();
    if (!text) return false;
    clearTimeout(hideTimer);
    if (
      activeElement && activeElement !== element && addedDescription &&
      activeElement.getAttribute('aria-describedby') === 'new-floating-tooltip'
    ) {
      activeElement.removeAttribute('aria-describedby');
      addedDescription = false;
    }
    activeElement = element;
    activeTouch = !!touch;
    var tip = ensureTooltip();
    tip.textContent = text;
    tip.hidden = false;
    positionTooltip(element);
    tip.classList.add('is-visible');
    if (document.activeElement === element && !element.hasAttribute('aria-describedby')) {
      element.setAttribute('aria-describedby', 'new-floating-tooltip');
      tip.id = 'new-floating-tooltip';
      addedDescription = true;
    }
    return true;
  }

  function hide(element, delay) {
    if (element && activeElement !== element) return;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(function () {
      if (!tooltip) return;
      tooltip.classList.remove('is-visible');
      tooltip.hidden = true;
      if (activeElement && addedDescription && activeElement.getAttribute('aria-describedby') === 'new-floating-tooltip') {
        activeElement.removeAttribute('aria-describedby');
      }
      addedDescription = false;
      activeElement = null;
      activeTouch = false;
    }, delay == null ? 80 : delay);
  }

  function isShowing(element) {
    return !!(tooltip && !tooltip.hidden && activeElement === element);
  }

  // Touch is handled by pointerdown alone: a touch also sends pointerover
  // before it and pointerout right after the finger lifts.
  document.addEventListener('pointerover', function (event) {
    if (event.pointerType === 'touch') return;
    var element = getTarget(event);
    if (element) show(element, false);
  });

  document.addEventListener('pointerout', function (event) {
    if (event.pointerType === 'touch') return;
    var element = getTarget(event);
    if (element && (!event.relatedTarget || !element.contains(event.relatedTarget))) hide(element);
  });

  document.addEventListener('focusin', function (event) {
    var element = getTarget(event);
    // A tap focuses the element after pointerdown already showed it.
    if (element && !isShowing(element)) show(element, false);
  });

  document.addEventListener('focusout', function (event) {
    var element = getTarget(event);
    if (!element || activeTouch) return;
    if (!event.relatedTarget || !element.contains(event.relatedTarget)) hide(element);
  });

  document.addEventListener('click', function (event) {
    var element = getTarget(event);
    if (!element) return;
    // A tapped hint stays up to be read, unless the tap did something.
    if (activeTouch && isShowing(element) && !event.target.closest(INTERACTIVE)) return;
    hide(element);
  });

  document.addEventListener('pointerdown', function (event) {
    var element = getTarget(event);
    if (event.pointerType !== 'touch') return;
    if (!element) {
      if (activeTouch) hide(null, 0);
      return;
    }
    if (show(element, true)) {
      var hold = touchHoldMs(element.getAttribute('data-tooltip'));
      hideTimer = setTimeout(function () { hide(element); }, hold);
    }
  });

  document.addEventListener('pointercancel', function (event) {
    if (event.pointerType === 'touch' && activeTouch) hide(null, 0);
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' || event.key === 'Esc') hide(null, 0);
  });

  function reposition() {
    if (activeElement && tooltip && !tooltip.hidden) positionTooltip(activeElement);
  }
  window.addEventListener('resize', reposition);
  window.addEventListener('scroll', function () { hide(); }, true);
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', reposition);
    window.visualViewport.addEventListener('scroll', function () { hide(); });
  }
})(typeof window !== 'undefined' ? window : globalThis);
