# План улучшения структуры кода

Цель — постепенно сделать репозиторий более читаемым и консистентным, не
останавливая разработку и не устраивая массовый рефакторинг.

## Зафиксированная исходная точка

- примерно 700 Python-файлов;
- примерно 470 HTML-шаблонов;
- крупные точки концентрации логики: `games/site/ui/*`, `games/models/`,
  `games/site/admin`, `games/ops/workers/jobs/recheck.py`;
- одновременно существовали новый и legacy UI (legacy удалён 2026-10-28,
  `/old/…` редиректит в новый UI);
- текущий тестовый вход — `run_tests.sh`, который уже включает responsive
  lint и проверку inline JavaScript;
- рабочее дерево при создании этого плана было изменено в
  `games/projection_events.py`, а также содержало незатреканные служебные
  файлы. Эти изменения не являются частью плана.

## Этапы

### 1. Базовые правила и наблюдаемость

Статус: начато.

- единый документ разработки и границ слоёв;
- правила для новых изменений и рефакторингов;
- список текущих проверок;
- позже — baseline статического анализа без требования исправить весь legacy.

Критерий готовности: новый агент может понять, где искать код и какие проверки
запустить, не изучая историю проекта.

### 2. Безопасный статический baseline

Статус: **начато** — [`ruff.toml`](../ruff.toml) (E/F/I; pyupgrade — отдельно), [`scripts/lint_python.sh`](../scripts/lint_python.sh) (changed files vs `origin/master`, в [`run_tests.sh`](../run_tests.sh)).

- выбрать один Python-инструмент для импортов, очевидных ошибок и базового
  style-check;
- сначала только измерить существующие нарушения;
- CI должен не допускать новых нарушений в изменённых файлах;
- массовое исправление старого кода делать отдельными тематическими сериями.

### 3. Первый домен для декомпозиции

Статус games refactor (2026): prod/tests на **`games.site.*`**, **`games.puzzles.*`**, **`games.realtime.*`**, **`games.identity`**, **`games.ops.*`**, **`games.club.*`**, **`games.daily.*`**, **`games.task_group.*`**. **Oct 2026:** ~120 корневых alias-файлов и каталоги `games/views`, `games/support`, `games/telegram`, … **удалены**; остались Django entry shims (`admin`, `provider`, `templatetags`, …) — **`agents/AGENTS.md`**. Settings: middleware/context/inlineedit/storage → **`games.site.http.*`** / **`games.ops.health.storage`**; allauth **`games.provider`**. Logger names (`games.views.new_ui`, …) не менять.

Main UI уже в `games/site/ui` + `games/site/views/pages/ui.py`; дальше — точечная декомпозиция без смены URL-контрактов:

1. составить карту функций и их вызывающих маршрутов;
2. сгруппировать код по устойчивым областям ответственности;
3. добавить или уточнить тесты существующего поведения;
4. перенести одну группу функций без изменения логики;
5. сохранить фасад совместимости, если он снижает риск импорта;
6. только после нескольких переносов удалить доказанную копипасту.

**Oct 26 follow-up:** убран barrel `games.site.views.pages.legacy` — `games.site.urls.{root,ui,old}` импортируют handlers напрямую; ladder tutorial в `games.daily.ladder.tutorial`; HTTP helpers в `games.site.http.request_util`; lazy `games.puzzles` и прямые offer-модели; `games/site/data/` (meta100 JSON); IAM templates в `infra/iam/`.

Не пытаться заранее придумать идеальную конечную структуру.

### 4. Повторяющиеся доменные операции

Искать и объединять только подтверждённые повторы вокруг контекста игры,
доступа, share-ссылок, actor/team state, временных интервалов и JSON payload.
Каждая новая общая операция должна иметь тематическое имя, тест контракта и
одного владельца.

### 5. Интеграции и worker-код

После первого домена отдельно разобрать повторяющиеся retry/error/logging
паттерны в Telegram, payments, recheck и analytics. Интеграционные контракты
и production-sensitive поведение проверять отдельными smoke-тестами.

Отдельно зафиксировать карту актуальных worker-очередей: для каждого worker
указать runtime (ECS/EB), queue и DLQ, CloudWatch log group, типы сообщений и
источник истины для deployment-конфигурации. Legacy EB-описания явно пометить
как legacy, чтобы агент не выбрал их вместо текущего ECS runtime.

### 6. UI-консистентность

Расширить существующие правила new UI: компоненты, tokens, modal, формы,
breakpoints и границы legacy Bootstrap. Новый UI не должен добавлять ещё один
параллельный паттерн.

## Защитные ограничения

- не трогать migrations без функциональной необходимости;
- не смешивать переименование файлов с изменением логики;
- не удалять legacy-код только из-за его возраста;
- не выносить код в общий модуль ради уменьшения числа строк;
- каждый перенос делать маленьким проверяемым коммитом;
- после каждого шага запускать тесты затронутого домена и `manage.py check`;
- перед merge сравнивать публичные URL, webhook и worker-контракты.

## Daily-game contract: текущая точка и следующий цикл

Подготовительный слой для следующей ежедневной игры уже начат:

- `games/daily/registry.py` — identity, расписание, capabilities, варианты
  results и ключи board/completion/share/statistics/projection/recheck adapters;
- `games/daily/archive.py` — нейтральная модель элементов архива;
- `games/daily/page_context.py` — общие labels, aria-навигация и statistics URL;
- `games/daily/board.py` — adapter dispatch для board payload и подготовки state;
- `games/daily/share.py` — adapter dispatch для share-card payload;
- `games/daily/results.py` — adapter contract для aggregate/task results;
- `games/daily/projection.py` — registry-driven scorer adapter version;
- `games/daily/progress_reset.py` — registry-driven recheck adapter selection;
- `games/daily/statistics.py` — adapter dispatch для агрегированной статистики;
- `games/daily/completion.py` — registry-backed adapter для replay-safe timing и
  analytics effects;
- `static/templates/site/partials/daily_task_board.html` — общий shell task board;
- `static/templates/site/partials/task_card.html` — generic `daily_board`
  contract для game-specific board templates при сохранении legacy `rd/ws`;
- daily board adapters также декларативно задают body template и wrapper policy;
- `games/site/ui/*`, Alphabetty play и partial renderer используют общий lifecycle
  context/URL builder;
- reset и statistics endpoints используют registry вместо отдельных списков игр;
- адвент и Криптики тоже в registry (`mechanics=single_answer`: одно обычное
  задание в день, без своих adapters); из него же читают карточки главной,
  напоминания, проверка выпусков в 22:00, отчёты админу, ссылки в /support и
  посты в канале (`channel_post_key`);
- `games/tests/test_daily_registry_wiring.py` — чеклист подсистем, которые ещё
  держат свой список: новая игра в registry роняет его, пока каждая не
  настроена или не помечена в `NOT_WIRED` с причиной;
- старые module paths остаются compatibility facades.

Следующий цикл делать в таком порядке:

1. Для новой игры определить adapter-контракт по реальному аналогу:
   state, ход, completion, UI payload, share card и results.
2. Подключить новую игру через registry, adapters и board template; общий
   lifecycle не должен получать новую ветку `if game.id`.
3. Покрыть новый контракт contract-тестами и только затем добавить
   game-specific механику хода.
4. Не обобщать task-type ветки в `attempt_views.py`, `models.py` и `recheck.py`,
   пока не появится второй реальный игровой алгоритм с тем же контрактом.

Ранее выполненные пункты этого цикла:

- подключить одну существующую игру к adapter-контракту и покрыть его
  contract-тестом;
- добавить общий template shell с game-specific board block;
- перевести results/statistics/reset/board/share dispatch на registry-driven
  границы без изменения URL и legacy module paths.

Не следует заранее объединять разные results payload или share-card builder:
их общая часть станет понятна после появления второго реального adapter.

## Первые задачи backlog

1. Добавить минимальный статический baseline для изменяемых Python-файлов.
2. Поддерживать карту маршрутов и handlers в `games/site/views/pages/ui.py` и `games/site/urls/ui.py`.
3. Выбрать одну группу повторяющейся подготовки контекста и покрыть её
   контрактом.
4. Перенести эту группу в тематический модуль без изменения поведения.
5. Повторить цикл для следующей группы только после проверки первого результата.
6. Создать canonical-карту worker-очередей и синхронизировать её с
   `games/ops/workers/contract.py`, ECS templates и AWS runtime; отдельно описать
   identity queue `interoves-identity` и её DLQ.

Успех измеряется не количеством удалённых строк, а тем, что новые изменения
становятся предсказуемыми, а количество новых нарушений не растёт.
