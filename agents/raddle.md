# Raddle (Лесенка) — контракт API и чеклисты

Код: bootstrap `games/raddle.py` → `games/puzzles/raddle/engine.py`; правила одного хода (что проверять, как продвигается лесенка, статус, баллы) — `games/puzzles/raddle/transition.py`; HTTP — `games/site/views/game/{attempt,raddle}.py`; UI — `static/js/task_group_page.js` (логика страницы; значения шаблона приходят через `window.interovesTaskGroupPage` из `static/templates/site/task_group.html`), `task-content/task-raddle.html`.

Матрица сценариев в коде: [`games/puzzles/raddle/contract.py`](../games/puzzles/raddle/contract.py) (источник правды для тестов).

## Клиентская архитектура

Решения клиента вынесены в **`static/js/raddle_state.js`** (`window.RaddleState`) —
DOM-free, тестируется в node. `task_group_page.js` только читает DOM и применяет
разрешённые эффекты.

| Что | Где | Зачем |
|-----|-----|-------|
| Матрица ответов сервера | `classifyAttemptResponse(data)` | один исполнитель для авто-режима и турнирной кнопки/Enter |
| Политика ретраев | `classifyRequestFailure(err, attempt, max, {idempotent})` | abort ≠ offline ≠ HTML 403 |
| In-flight + «то же значение» | `createRequestRegistry()` | живёт в памяти, а не на DOM → переживает `applyNewUiTaskHtml` |
| Сессия ввода | `createInputSession()` | `owner: real\|pin`, `keyboardState`, `anchor`, dismiss-окно |
| Что чему разрешено | `SOURCE_EFFECTS` / `mayApplyEffect(source, effect)` | passive viewport/scroll не могут `focus()` и `scrollTo()` |
| Куда каретку | `decideInputTarget()` | `pin` / `real` / `blur` / `keep` |
| Черновик напарника | `shouldApplyRemoteDraft()` | локальное редактирование важнее remote |
| Каскад | `shouldCascadeSubmit()` | только вне турнира; закрытая клавиатура цепочку не обрывает |

**Источники событий** (`SOURCE_EFFECTS`): `init`, `user.pointer`, `user.key`,
`user.tab`, `user.input`, `server.advance`, `server.feedback`, `live.update`,
`viewport.resize`, `viewport.scroll`, `page.scroll`, `keyboard.closed`, `pause`.
Различаются **`moveFocus`** (перенести каретку на другое поле) и
**`restoreFocus`** (вернуть туда, где сессия уже была). `live.update` умеет
только второе; passive viewport-хендлеры — ни то, ни другое.

В `task_group_page.js` текущий источник задаётся через `withRaddleSource(source, fn)`;
вложенные `setRaddleFocus` → `updateRaddleStickyPin` → перенос фокуса читают его,
чтобы не тащить параметр через все сигнатуры. Дефолт — самый строгий из
пересобирающих пин (`live.update`).

**«Пин владеет вводом»** определяется `raddleSession.ownsPin()`, а не
`document.activeElement`: Android сохраняет focus после Back.

Пин пересобирается только при смене подписи (`data-raddle-pin-signature`:
ступеньки + структурные классы + form id). `--wrong` / `--checking` в подпись не
входят — их зеркалит `syncRaddleStickyPinRowState`. Каждая пересборка убивает
сфокусированный proxy-input и на части Android закрывает IME.

## Главный принцип

> UI может перерисовывать задание и переносить фокус **только** когда сервер явно сигнализирует продвижение состояния.

Косвенные признаки (`update_task_html_new` в ответе, `status: ok`, наличие слова в `solved_indices`) **не** являются сигналом к перерисовке.

## Контракт `/send_attempt/<task_id>/` (raddle)

| Ситуация | `status` | Флаги | Клиент (`applyRaddleAttemptResponse`) |
|----------|----------|-------|-------------------------------------|
| Верно в этой попытке | `ok` | `raddle_correct: true` | `applyNewUiTaskHtml` + `focusRaddleNext` при активной сессии ввода |
| Неверно | `ok` | `raddle_correct: false` | красная строка, ввод **не** трогать |
| Уже решено (лаг) | `ok` | `raddle_needs_sync: true` | синхронизация HTML + фокус при активной сессии ввода |
| Устаревший UI (не playable) | `ok` | `raddle_needs_sync` + `raddle_stale_ui` | только HTML (без focusRaddleNext), Attempt не пишется |
| Дубликат неверного | `duplicate` | `raddle_duplicate_solved: false` | красная строка + сообщение, **без** HTML |
| Дубликат после успеха | `duplicate` | `raddle_duplicate_solved: true` | синхронизация HTML + фокус при активной сессии ввода |

`raddle_word_index` — индекс слова из посылки (0-based), всегда при raddle-ответах.

### Сервер

- `raddle_correct` = слово из посылки совпало с эталоном **и** попало в `solved_indices` (не путать с `Partial` — это статус прогресса по всему заданию).
- `raddle_needs_sync` — попытка не зачла, но слово уже в `solved_indices` (повтор после лага).
- При `DuplicateAttemptException` для raddle: `raddle_duplicate_solved` по chain state; `update_task_html_new` **только** если solved.

### Клиент (авто-режим, не турнир)

- Блокировка двойной отправки **того же** значения — `raddleRequests.markSubmitted()`; ставится только после того, как fetch реально ушёл; сбрасывается при ошибке сети, при `length !== maxlength` (`onChange`), при sync и по явному Enter / «Повторить».
- **Мгновенный вердикт** (если на `.new-raddle-task` есть `data-offline-spec`, см. `docs/offline-play-plan.md`, фаза 1): до отправки слово проверяется `OfflineVerify.verifyWord`; при `Wrong` строка сразу получает `--wrong` (спиннер снимается), при `Ok` ничего не меняется до ответа сервера — перерисовка и фокус по-прежнему только по `raddle_correct`/`raddle_needs_sync`. Вердикт уходит в POST как `client_verdict`; сервер сверяет его и алертит расхождения. Проверка асинхронная (SHA-256), поле за это время может измениться (Android IME, 2026-12-08): `RaddleState.settleVerdict` перечитывает поле и перепроверяет новое слово, а POST, все его автоповторы и запись в очереди несут **именно проверенное слово**, а не повторное чтение поля. Без атрибута, без `crypto.subtle` (не https) или при чужой версии spec вердикта нет — поведение прежнее.
- **Оптимистичная игра и офлайн** (`data-offline-pack-url`, фаза 2 плана): пакет кусочков грузится в фоне (`raddleOfflinePacks`). Когда пакет есть, **каждый** ход (онлайн тоже) уходит в `InterovesOutbox` и играется локально, поле не блокируется; очередь отправляется сразу. После того как очередь опустела (`finishRaddleOutboxScope`): сервер не согласился (`raddle_correct` ≠ `client_verdict`, `raddle_needs_sync`, статус не ok/duplicate) → карточка с сервера; игра завершена или на экране ещё серверная карточка старше ходов → HTML последнего ответа; иначе локальная карточка остаётся (серверная сохраняется для открытия без сети при каждом ответе). Плашка «нет связи» — только без сети или если ход ждёт дольше 10 с. Без пакета (первые ~1,5 с) ход идёт по-старому. Механика хода: `prepareRaddleOfflineMove` собирает карточку (`OfflineRaddlePack.assembleCard`) и отдаёт **тот же ответ, что дал бы сервер**, в `applyRaddleAttemptResponse` — дальше обычный путь (перерисовка, фокус, пин). Собранная карточка помечена `data-offline-assembled`. При сети очередь уходит на `/send_attempt/` по порядку, потом серверная карточка заменяет локальную. Ассист сбрасывает пакет (тиры зашиты в кусочки). Новые поля в контексте строки/подсказки → проверь `slot_keys` (тест `PackConflict`).
- Каждая отправка несёт `client_event_id` (UUID, `static/js/client_event_id.js`), один на все её автоповторы. Сервер пишет `ClientEventReceipt` в той же транзакции, что и Attempt, и на повтор с тем же id отвечает **исходным** вердиктом (`client_event_replayed: true`) до проверки «не playable» и дубликата. Поэтому abort/timeout авто-ретраится (до 3 попыток), как и TypeError (offline). Id чужого актора/задания → `status: client_event_conflict`, без записи. HTML 403 не ретраится и **не** маскируется под «Ошибку сети» (отдельный текст «Сессия устарела»).
- In-flight ключ `taskId:wordIndex` живёт в `raddleRequests` (память, не DOM) и переживает `applyNewUiTaskHtml`: чужой live-update не запускает второй POST того же слова.
- Если строка уже `new-raddle-row--solved` после live-HTML, «Ошибку сети» не показываем.
- `paste` — fallback через `setTimeout(0)` только если busy / уже отправлено.
- **Mobile sticky-пин** — отдельный контракт ниже. Коротко: пока текущая пара
  уехала под шапку, пин — актуальное поле (ввод, клавиатура, фокус); страница
  при этом не прыгает к настоящей строке. `activeElement` не означает открытую
  клавиатуру (Android оставляет фокус после Back). Async-ответ и каскад вызывают
  `focus()` только пока активна явная сессия ввода. Неверный ответ DOM поля не
  меняет и программно не фокусирует.
- Разделение: `syncRaddleUiAfterAdvance` (перерисовка) vs `showRaddleWrongFeedback` (локальная обратная связь).
- **Черновики середины** (`is_draftable` / `data-raddle-draft`): инпут без формы и без auto-submit; сервер по-прежнему принимает только крайние из `playable_word_indices`. Текст в `ChainTaskState.drafts` (и локальный `sessionStorage`), live-событие `raddle.ui_state` без перерисовки HTML. Не перезаписываем поле, в котором напарник сейчас печатает.
- **Зачёркивание unused-подсказок:** то же `raddle.ui_state` / `clue_marks`; кружок по-прежнему только UI, на проверку не влияет.
- **Каскад после advance:** после `focusRaddleNext` если выделенный playable уже полный и есть `data-raddle-auto` — `submitRaddleAuto` (цепочка с того же конца). Цепочка идёт до конца и без сессии ввода (Android закрывает IME при перерисовке); без сессии шаг только не вызывает `focus()`. В турнире каскада нет (нет auto).
- **Метки подсказок:** кружок у unused clues — только UI (`sessionStorage`), на проверку не влияет; в «Использованные» кружка нет.

## Мобилка: sticky-пин текущей пары

Источник правды для UX. Код: `static/js/task_group_page.js`,
`static/js/raddle_keyboard_dismiss.js`, `.new-raddle-sticky-pin` в `new.css`.
Только узкий layout (`max-width: 919px`); на десктопе пина нет.

«Проскроллено вниз» = текущая **выделенная пара** уехала под шапку **в видимой
области** (`visualViewport`, не сырой layout: клавиатура сдвигает экран).

### Желаемое поведение

1. **Пин как дубль.** Если пара под шапкой, а задание ещё на экране — текущая
   выбранная форма продублирована в sticky-пине под шапкой. Пин **всегда виден**,
   клавиатура открыта или закрыта — не важно. В пине та же пара (слово + сосед),
   те же буквы, что уйдут как ответ.
2. **Пин — актуальное поле.** Пока пин показан, ввод, стирание, IME,
   открытие/закрытие клавиатуры и каретка живут **в пине**. Настоящая строка в
   лесенке только зеркалит значение; фокус и `scrollIntoView` на неё не
   переводим — иначе страницу уносит вверх. Скролл самой лесенки (читать
   ступеньки ниже) пина и клавиатуру не сбрасывает.
3. **Верный ответ.** Пин сменяется на следующую playable ступеньку (шли сверху —
   вниз, `ref-role=prev`; шли с конца — вверх, `ref-role=next`). Фокус сразу в
   новом поле пина, клавиатура не пропадает, страница **никуда не скроллится**.

### Что ещё обязательно (иначе снова ломается)

- Пара целиком видна под шапкой — пина нет, печатаем в настоящей форме.
- Пин появляется, как только **верхняя кромка** пары ушла под шапку, как повёл
  бы себя настоящий `position: sticky`. Ждать, пока первая строка скроется
  целиком, нельзя: это и есть «фиксируется слишком поздно».
- Отступ сверху = **реально видимая** часть `.new-nav`, не константа
  `--new-ui-scroll-margin-top`. Шапка sticky в layout viewport: при открытой
  клавиатуре страница «панится» и меню уезжает выше экрана. Тогда пин обязан
  встать в самый верх, иначе висит под пустой полосой там, где меню уже нет.
- Страница при вводе ответа **не скроллится**. `scrollIntoView` к подсказке —
  только когда подсказка и есть цель действия (нажали 💡, `revealClue: true`).
- Смотришь слова **выше** текущей пары (пара уехала вниз за экран) — пина нет.
  Иначе задвоение «поле сверху + живая пара ниже».
- Вернул пару на экран скроллом вверх — пин прячется, фокус в настоящее поле
  **без** рывка страницы. Клавиатурный pan — не скролл: он пин не прячет
  (см. pan-hold ниже).
- Пока пин показан, содержимое исходных строк в лесенке скрыто
  (`is-raddle-pin-source`, `visibility: hidden` — высота и рамки на месте).
  Задвоение должно быть невозможно структурно, а не «по геометрии».
- Back или тап по пустому месту закрывает клавиатуру, но **не** переносит
  каретку/подсветку на слово выше (ghost-click, кража фокуса браузером).
  Явный тап по другой строке — переключает.
- Неверный ответ: текст и фокус на месте (в пине, если он был актуален).
- Live-update напарника не сбивает ввод, фокус и скролл.
- 💡 в пине жмёт ту же подсказку, что у настоящей строки.
- Черновик середины по-прежнему не перекрашивает крайние playable.

### Антипаттерны (уже обжигались)

- Прятать пин, потому что клавиатура «вытащила» настоящее поле в visualViewport.
- Держать пин «раз уж открыт», когда пользователь смотрит слова выше пары.
- Держать пин «раз уж в нём печатают», когда пара уже целиком на экране: это и
  есть задвоение оригинала и копии, которое видно на телефоне.
- Заменять клон на `position: sticky`: строка таблицы прилипает только внутри
  своей таблицы, а пин нужен и когда лесенка уехала, а на экране подсказки
  (в мобильном стеке они ниже). Плюс `overflow: hidden` на `.new-raddle-table` и
  `overflow-x: auto` на `.new-taskcard__text` делают sticky неработающим.
- После верного слова вызывать `focus()` на настоящее поле под шапкой.
- Звать `scrollIntoView` из `setRaddleFocus` без разбора: он вызывается на каждый
  тап, верный ответ, live-update и перерисовку — страницу будет уносить к
  подсказке ровно в момент ввода ответа.
- Считать отступ пина от `--new-ui-scroll-margin-top`: константа не знает, что
  шапку уже не видно.
- Писать буквы в пин, пока он `display: none` (IMask рисует пустое).
- Скроллить пару к низу/верху экрана при закрытии клавиатуры.

### Статус в коде (не путать с целью)

Пин показывается, когда пара уехала под шапку в visualViewport
(`RaddleKeyboardDismiss.shouldShowStickyPin`). Геометрия решает первой; если
смотришь слова выше (пара ниже экрана) — прячет всегда.

Единственное исключение — **pan-hold** (`raddleSession.pinKeepsPan()`, **не**
`activeElement`): пока в пине печатают и пользователь ещё не скроллил, пин
остаётся, даже если клавиатурный pan вернул настоящую пару в остаток экрана —
иначе фокус уехал бы назад и страницу дёрнуло. Первый жест скролла
(`noteUserScroll`) hold снимает, сессию пина при этом не закрывая: дальше судьбу
пина решает только положение пары. Программный `setOwner('pin')` из проходов
видимости hold **не** возвращает — иначе инерционный скролл снова прилипал бы
к пину.
Пока пин на экране и есть сессия ввода, фокус переводится в клон; скролл
лесенки сессию пина не сбрасывает (скролл при вводе в настоящее поле — сбрасывает).
После advance фокус остаётся в пине, страница не скроллится. Настоящее поле
только зеркалит значение без `scrollIntoView`.

Вертикаль пина целиком в `positionRaddleStickyPin`, в CSS `top: 0`.
`position: fixed` считается от layout viewport, поэтому
`translateY(visualViewport.offsetTop + видимая часть шапки)`: первое слагаемое
не даёт пину уехать за экран при открытой клавиатуре, второе
(`RaddleState.visibleNavOffset`, замер `.new-nav`) поднимает пин к самому верху,
когда меню уже панингом ушло из видимой области.

## Куда уходит фокус после хода

Сервер отдаёт `default_focus_index` = **первая playable сверху**
(`games/raddle.py`). Клиент не имеет права принимать это за «текущую пару»:
решающий снизу вверх иначе получает прыжок фокуса на верх лесенки.

- `initRaddleUi` (то есть каждая перерисовка через `applyNewUiTaskHtml`:
  live-update напарника, `raddle_stale_ui`) держится за `raddleSession.anchor`,
  а не за `data-default-focus`. Anchor переживает замену HTML и закрытие
  клавиатуры.
- Если запрошенная ступенька уже не playable (напарник её взял, черновик
  середины, только что решённое своё слово), берётся **ближайшая** playable в
  сторону движения: `RaddleState.pickNearestPlayable`. Брать
  `querySelector('.new-raddle-row--playable')`, то есть первую по документу,
  нельзя — это ровно тот прыжок на верх лесенки.
- Направление движения — `raddleSession.direction`, пишется в `setRaddleFocus`
  из `data-ref-role` текущей пары (`next` = идём вверх). Оно живёт дольше
  сессии ввода: перерисовка после закрытой клавиатуры тоже должна знать сторону.

## Тесты

```bash
../venv/interoves_django/bin/python manage.py test \
  games.tests.test_raddle games.tests.test_raddle_send_attempt \
  games.tests.test_raddle_response_contract games.tests.test_raddle_ui_sync
node static/js/raddle_state.test.js
node static/js/raddle_keyboard_dismiss.test.js
node static/js/raddle_tab_nav.test.js
node static/js/raddle_masked_input.test.js
../venv/interoves_django/bin/python scripts/check_inline_js_syntax.py static/templates/site/task_group.html
node --check static/js/task_group_page.js
```

- `test_raddle.py` — checker, UI context, парсинг.
- `test_raddle_send_attempt.py` — интеграция view: ok / wrong / duplicate / needs_sync.
- `test_raddle_response_contract.py` — матрица контракта непротиворечива **и** совпадает с клиентской в `raddle_state.js` (ids, порядок, флаги, покрытие в JS-тесте).
- `test_raddle_ui_sync.py` — черновики и метки подсказок через `/send_raddle_ui/`.
- `raddle_state.test.js` — матрица ответов, ретраи, in-flight/paste дедупликация, сессия ввода и Android Back, effect gate, focus real↔pin, remote drafts, каскад, вердикт ↔ отправляемое слово (`settleVerdict`).
- `raddle_keyboard_dismiss.test.js` — ghost-focus и геометрия sticky-пина (`visualViewport`).
- `check_inline_js_syntax.py` — `node --check` для inline-конфига в `task_group.html` (Django-теги нейтрализуются); сам код страницы — `node --check static/js/task_group_page.js`.

## PR checklist (raddle / task_group_page.js)

Перед merge изменений в авто-submit или `send_attempt` для raddle:

- [ ] Новый флаг ответа добавлен и в `RADDLE_RESPONSE_SCENARIOS`, и в `RESPONSE_MATRIX` (`raddle_state.js`)? Иначе `test_raddle_response_contract` падает.
- [ ] Есть ли вызов `applyNewUiTaskHtml` без `raddle_correct` / `raddle_needs_sync` / `raddle_duplicate_solved`?
- [ ] Новый `focus()` / `scrollTo()` объявлен через `withRaddleSource` с честным источником (не из passive viewport-хендлера)?
- [ ] Сбрасывается ли submit-lock при `catch` и когда `postRaddleAutoForm` вернул `false`?
- [ ] Автоповтор после abort/timeout идёт с тем же `client_event_id`, а новая отправка (Enter, «Повторить») — с новым? In-flight того же слова переживает замену HTML?
- [ ] Черновик середины / зачёркивание подсказки уходят через `send_raddle_ui` без `applyNewUiTaskHtml`?
- [ ] Может ли один жест (paste + input) отправить два одинаковых запроса?
- [ ] При `duplicate` без `raddle_duplicate_solved` фокус остаётся на текущей строке?
- [ ] Tab/Shift+Tab между полями лесенки минует 💡 и не сбрасывается защитой фокуса?
- [ ] Обновлены ли тесты в `test_raddle_send_attempt.py` при новых флагах ответа?

## PR checklist (responsive / new.css)

Перед merge изменений в `task-raddle.html` или raddle-секцию `new.css` — см. также **[agents/AGENTS.md](AGENTS.md) § Responsive layout**:

- [ ] `@media (max-width: …)` для stack использует `919px` (на единицу меньше `--new-break-wide`), не другой magic number?
- [ ] `.new-raddle-task` с `container-type: inline-size` и `@container raddle-task` на `--raddle-layout-stack`?
- [ ] Правая колонка: `minmax(var(--raddle-clues-min), 1fr)`, не `minmax(0, 1fr)`?
- [ ] Поля ввода: `min-width: 0`, `max-width: 100%`?
- [ ] Ручная проверка viewport **560px** (stack, длинные слова), **800px** (stack, без полоски подсказок), **1000px** (две колонки, подсказки читаемы)?
- [ ] `./scripts/lint_new_ui_responsive.sh` проходит?

## Smoke перед деплоем (~5 мин, Firefox incognito)

Игра «Лесенка», анонимный режим, DevTools → Network (фильтр `send_attempt`).

- На Android набрать в поле 2–3 буквы подряд: клавиатура остаётся открытой.
  Если пара под шапкой — sticky-пин показывает тот же текст и является полем
  ввода; страница не прыгает к настоящей строке.

1. **Tab / Shift+Tab** — переход к следующему / предыдущему полю ввода (включая черновики), минуя 💡; с первого/последнего поля Tab уходит с лесенки как в обычной форме.
2. **Неверное с клавиатуры** — красная строка, текст в поле остаётся, фокус на месте.
3. **То же неверное + Enter** — `duplicate`, сообщение, поле **не** стирается, фокус **не** прыгает.
4. **Другое неверное** — снова красная строка на **этой** строке.
5. **Paste полного слова** — в Network ровно **один** POST на слово.
6. **Верное слово** — строка закрывается, фокус на следующей playable.
7. **Throttle Slow 3G** — верный ответ, повтор того же → `duplicate` + `raddle_duplicate_solved: true`, UI синхронизируется **без** лишнего шага.
8. **Черновик середины** — ввод в некрайнее поле: hourglass, **нет** POST; фокус на draft **не** перекрашивает крайние.
9. **Каскад** — заполнить следующее среднее верным словом, сдать текущее крайнее → следующий POST уходит сам (если полный черновик).
10. **Кружок подсказки** — strikethrough на unused; после ухода подсказки в «Использованные» кружка и struck нет.
11. **Sticky при скролле вниз** — пара под шапкой, клавиатура открыта: пин виден,
    в него можно вводить и стирать; Back закрывает клавиатуру, каретка на той же
    паре; верное слово сменяет пин на следующую ступеньку **без** скролла страницы.
12. **Слова выше пары** — проскроллить к более ранним словам: пина нет (нет задвоения).
13. **Закрытие клавиатуры** — начать ввод, Android Back: клавиатура сама не
    открывается от scroll/viewport; async-ответ не возвращает её, если сессию
    уже сняли.
14. **Back во время запроса** — закрыть клавиатуру до ответа wrong/correct:
    async-ответ не открывает её повторно; каскад полных черновиков всё равно
    досдаётся (без фокуса и клавиатуры).

При багрепорте приложить из Network JSON ответа: `status`, `raddle_correct`, `raddle_needs_sync`, `raddle_duplicate_solved`, `raddle_word_index`.

## Туториал (`/ladder/tutorial/`)

Учебная Лесенка — настоящее задание raddle в отдельной `TaskGroup`
(`label='ladder_tutorial'`, `games/tutorials/ladder.py`), вне архива, как
черновик предложения. Страница — обычный `new_task_group_page` с
`ladder_tutorial_task`: та же разметка, тот же JS `task_group_page.js`, тот же
`/send_attempt/`. Каждый заход сбрасывает прогресс актора; решение не пишет
`PlayerStartedGame` / `PlayerCompletedGame` и цели аналитики.

Отличается только слой попапов: `site/partials/ladder_tutorial_overlay.html` +
`static/js/ladder_tutorial.js` (+ `tutorial_shell.js`). Он читает настоящий DOM
доски и реагирует на перерисовку карточки; подсветку пары двигает через
`window.setRaddleFocusForTask` (тот же `setRaddleFocus` + `moveAnchor`).
Не добавляйте туториальных развилок в `task-raddle.html` и в логику доски.
