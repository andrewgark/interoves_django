/*
 * Game icons in the header (site/base.html): on narrow screens they scroll
 * sideways, and players did not see that there was more. While icons are
 * hidden past an edge, that edge fades out and an arrow button scrolls on;
 * a fresh-release dot hidden past the right edge shows on the arrow. The
 * open page's icon is scrolled into view, and a mouse wheel scrolls the row.
 * A few first visits get a short nudge of the row until it has been scrolled.
 */
(function () {
  'use strict';

  var rail = document.querySelector('[data-nav-rail]');
  if (!rail) return;
  var track = rail.querySelector('[data-nav-rail-track]');
  var prev = rail.querySelector('[data-nav-rail-prev]');
  var next = rail.querySelector('[data-nav-rail-next]');
  if (!track || !prev || !next) return;

  // Fewer pixels than this past an edge count as the edge itself.
  var SLACK = 4;
  var NUDGE_KEY = 'interoves_nav_rail_nudges';
  var NUDGE_LIMIT = 3;
  var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function overflowing() {
    return track.scrollWidth - track.clientWidth > SLACK;
  }

  function freshPastRightEdge() {
    var edge = track.getBoundingClientRect().right - SLACK;
    var dots = track.querySelectorAll('.new-fresh-dot');
    for (var i = 0; i < dots.length; i++) {
      var item = dots[i].closest('.new-nav__section') || dots[i];
      if (item.getBoundingClientRect().left + item.offsetWidth / 2 > edge) return true;
    }
    return false;
  }

  function update() {
    var scrollable = overflowing();
    var left = track.scrollLeft;
    var more = track.scrollWidth - track.clientWidth - left;
    var atStart = !scrollable || left <= SLACK;
    var atEnd = !scrollable || more <= SLACK;
    rail.classList.toggle('has-more-left', !atStart);
    rail.classList.toggle('has-more-right', !atEnd);
    prev.hidden = atStart;
    next.hidden = atEnd;
    rail.classList.toggle('has-fresh-right', !atEnd && freshPastRightEdge());
  }

  function page(direction) {
    var step = Math.max(track.clientWidth * 0.7, 60) * direction;
    track.scrollBy({ left: step, behavior: reduceMotion ? 'auto' : 'smooth' });
  }

  prev.addEventListener('click', function (e) {
    e.preventDefault();
    page(-1);
  });
  next.addEventListener('click', function (e) {
    e.preventDefault();
    page(1);
  });

  var userScrolled = false;
  var frame = 0;
  track.addEventListener('scroll', function () {
    if (frame) return;
    frame = window.requestAnimationFrame(function () {
      frame = 0;
      update();
    });
  }, { passive: true });
  ['pointerdown', 'touchstart', 'wheel'].forEach(function (type) {
    track.addEventListener(type, function () { markScrolled(); }, { passive: true });
  });
  [prev, next].forEach(function (button) {
    button.addEventListener('click', function () { markScrolled(); });
  });

  // A vertical wheel over the row scrolls it sideways (mouse on a narrow window).
  track.addEventListener('wheel', function (e) {
    if (!overflowing() || e.ctrlKey) return;
    if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    var before = track.scrollLeft;
    track.scrollLeft += e.deltaY;
    if (track.scrollLeft !== before) e.preventDefault();
  }, { passive: false });

  function readNudges() {
    try {
      return parseInt(window.localStorage.getItem(NUDGE_KEY) || '0', 10) || 0;
    } catch (err) {
      return NUDGE_LIMIT;
    }
  }

  function writeNudges(n) {
    try {
      window.localStorage.setItem(NUDGE_KEY, String(n));
    } catch (err) { /* private mode: no nudges, nothing to remember */ }
  }

  function markScrolled() {
    if (userScrolled) return;
    userScrolled = true;
    writeNudges(NUDGE_LIMIT);
  }

  function revealCurrent() {
    var current = track.querySelector('.new-nav__section[aria-current="page"]');
    if (!current || !overflowing()) return false;
    var box = track.getBoundingClientRect();
    var item = current.getBoundingClientRect();
    // Room for the arrow over the faded edge.
    var margin = 40;
    if (item.right > box.right - margin) {
      track.scrollLeft += item.right - box.right + margin;
      return true;
    }
    if (item.left < box.left + margin) {
      track.scrollLeft -= box.left + margin - item.left;
      return true;
    }
    return false;
  }

  function nudge() {
    if (reduceMotion || userScrolled || !overflowing() || track.scrollLeft > SLACK) return;
    var shown = readNudges();
    if (shown >= NUDGE_LIMIT) return;
    writeNudges(shown + 1);
    rail.classList.add('is-nudging');
    window.setTimeout(function () {
      rail.classList.remove('is-nudging');
    }, 1300);
  }

  var scrolledToCurrent = revealCurrent();
  update();
  if (window.ResizeObserver) {
    new ResizeObserver(update).observe(track);
  } else {
    window.addEventListener('resize', update);
  }
  // Icon fonts and fresh dots (daily_edition_nav.js) can land after this script.
  window.addEventListener('load', update);
  document.addEventListener('interoves:daily-fresh-changed', update);
  if (!scrolledToCurrent) window.setTimeout(nudge, 900);
})();
