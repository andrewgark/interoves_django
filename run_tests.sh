#!/usr/bin/env bash
# Same venv as run_server.sh — ../venv/interoves_django from repo root
set -euo pipefail
cd "$(dirname "$0")"
bash ./scripts/lint_new_ui_responsive.sh
bash ./scripts/lint_new_ui_tooltips.sh
bash ./scripts/lint_python.sh
PYTHON="../venv/interoves_django/bin/python3"
# The task group page script (static, plus its inline config) is not covered
# by any Django test.
if command -v node >/dev/null 2>&1; then
  "$PYTHON" scripts/check_inline_js_syntax.py static/templates/site/task_group.html
  node --check static/js/task_group_page.js
  node --check static/js/alphabetty_page.js
  node --check static/js/replacements_board.js
  # Salad: «Предложить как находку» on the board and the author's decisions.
  node --check static/js/salad_find_suggest.js
  node --check static/js/salad_word_votes.js
  node --check static/js/salad_find_review.js
  node static/js/replacements_board.test.js
  # Masked answer fields (Ladder, Cryptics) and the page's own answer check.
  node static/js/raddle_masked_input.test.js
  node static/js/answer_mask.test.js
  # Порошки: two syllables before the attempt is sent.
  node static/js/poroshok.test.js
  node static/js/split_answer_form.test.js
  node static/js/offline_normalize.test.js
  node static/js/offline_verify.test.js
  # Gift subscription card picture (subscription page).
  node static/js/gift_card.test.js
  # Bug reports: recent JS errors and page state sent with the report.
  node static/js/client_diagnostics.test.js
  # [data-tooltip] hints: placement for mouse and touch, kept on screen.
  node static/js/new_tooltips.test.js
  # Support console: daily game schedules.
  for script in static/js/support_schedule_tabs.js static/js/support_daily_console.js \
      static/js/support_ladders.js static/js/support_alphabetty.js static/js/support_word_salad.js \
      static/js/support_week_tasks.js static/js/support_censorly.js static/js/support_simple_daily.js static/js/support_day_hints.js; do
    node --check "$script"
  done
  node static/js/support_daily_console.test.js
  # Abyss buttons on the authors' pages («Мои Лесенки», «Мои Салатики»).
  "$PYTHON" scripts/check_inline_js_syntax.py static/templates/site/offer_ladder.html static/templates/site/create_salad.html static/templates/site/create_alphabetty.html static/templates/site/create_cryptic.html static/templates/site/create_poroshki.html static/templates/site/abyss.html static/templates/site/partials/hub_abyss.html static/templates/site/partials/abyss_play.html
  node --check static/js/single_answer_offer.js
  node static/js/abyss_author.test.js
  # «Отозвать» on the same pages.
  node --check static/js/offer_censorly.js
  node static/js/offer_withdraw.test.js
fi
TEST_SETTINGS="${DJANGO_TEST_SETTINGS:-interoves_django.test_settings}"
exec "$PYTHON" manage.py test --settings="$TEST_SETTINGS" --keepdb "$@"
