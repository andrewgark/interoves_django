# Censorly matching: agent playbook

Читать перед любой правкой матчинга Цензурок. Алгоритм (сущности,
дерево решений, банк корней) описан в
[docs/censorly-matching-algorithm.md](../docs/censorly-matching-algorithm.md),
что сделано и что осталось — в
[docs/censorly-matching-refactor-plan.md](../docs/censorly-matching-refactor-plan.md),
роадмап и журнал — в [docs/censorly-dictionary-roadmap.md](../docs/censorly-dictionary-roadmap.md).

## Что живое

Реализация матчинга одна: `games/puzzles/censorly/lexical/`. Решение по
паре принимает `MATCHER.relation(guess_word, target_word)`
(`lexical/deciders/matcher.py`), слова строит `ANALYZER`
(`deciders/analyzer.py`). `semantics.explain(g, t)` — та же функция для пары
слов без статьи.

Регрессионные тесты пиши через `matching_lemmas(tokens, guess)`,
`explain(guess, target)` или
`MATCHER.relation(ANALYZER.guess(g), ANALYZER.target(t, article_lemma=l))`.
Новый слой или шлюз: и предикат, и ключи индекса в одном классе в
`deciders/layers.py`; тест `IndexAgreesWithMatcherTests` сверит их.

Перед правкой матчера сними снимок и сравни после:
`python -m games.puzzles.censorly.offline.tools.matching_snapshot --out /tmp/snap`.

## Жалоба → слой

Сначала воспроизведи:

```bash
../venv/interoves_django/bin/python -m games.puzzles.censorly.offline.tools.review.explain_pair ВВОД ОТКРЫТОЕ
```

Посмотри `FINAL`, `source=` у обеих сторон и `detail`.

| Симптом в `explain_pair` | Куда чинить |
|---|---|
| FALSE NEGATIVE, `source=UNRESOLVED`, `morph X matches 0 game roots` | `data/reviewed_opaque_roots.tsv` (вся семья Тихонова), трек A |
| FALSE NEGATIVE, `source=ABSENT` или `UNRESOLVED` у наречия или производного, а однокоренное слово с корнем есть (обычно → обычный) | `data/reviewed_nest_anchors.tsv` (структура копируется с sense), очередь `wiktionary.nest_queue`, трек W4 |
| FALSE NEGATIVE, `source=ABSENT` у базового слова | `data/reviewed_derived_roots.tsv`, трек B |
| FALSE NEGATIVE, `UNRESOLVED` составного (`a+b`) | `reviewed_derived_roots.tsv` с полной структурой, трек C |
| FALSE NEGATIVE, часть не открывает составное с префиксоидом (сериал → телесериал) | `data/compound_heads.tsv`: составное → голова в нужном смысле; только в эту сторону, голову не открывает |
| FALSE NEGATIVE, `matches 2 game roots` | `data/reviewed_existing_root_assignments.tsv`, трек D |
| FALSE NEGATIVE, имя собственное ↔ прилагательное | `lexical/match/proper_names.py`, трек P; кластер заменяет членам корень, поэтому однокоренные слова вне кластера откалываются: проверяй `review.cluster_split_audit` (тест требует 0), намеренный раскол — `data/proper_cluster_splits.tsv` |
| FALSE POSITIVE через общий корень семьи | sense-сплит в `data/sense_assignments.tsv` / `data/sense_rules.tsv`, скилл `censorly-root-family`, трек F; неразмеченный остаток семьи — очередь `data/sense_review_queue.tsv`, проверенный остаток — `data/sense_family_remainders.tsv`; слова вне словаря на голом корне полностью размеченной семьи (появиться при появление) — очередь `data/sense_orphan_queue.tsv`; смысл, распавшийся по корням, — `data/sense_roots.tsv` (тест требует актуальности, перегенерация `offline/tools/sense_review_queue.py`) |
| FALSE POSITIVE, `source=UNIQUE_SPELLING_FALLBACK` (вена → венок) | `data/rejected_fallback.tsv` + верный корень в `reviewed_derived_roots.tsv`, трек E |
| FALSE POSITIVE через маловероятное чтение слова статьи (ушей → ушить, века → веко) | уже режется само: `READINGS.likely_lemmas` оставляет слову статьи лемму токенизатора и чтения со score ≥ `UNLIKELY_READING` (0.1); краткие прилагательные и наречия не трогает; чтение остаётся, если статья пишет эту лемму однозначно в другом месте (`attested_lemmas`: заголовок «Сталь» сохраняет сталь у «стали»). Вероятное чужое чтение — строки ниже |
| FALSE POSITIVE через ошибочное чтение pymorphy | `data/rejected_readings.tsv` (везде; если pymorphy ставит это чтение первым, токенизатор берёт следующее, и сохранённая лемма тоже меняется: род → родиться, осадок → осадка, поднимай `CENSORLY_SPLITTER_VERSION`) или `data/target_readings.tsv` (при лемме, выбранной токенизатором; сохранённую лемму не меняет, а по ней игра открывает все токены разом) |
| FALSE POSITIVE: у двух частей речи одна лемма, а смыслы разные (знать: глагол и «знать» как аристократия) | `data/homonym_lemmas.tsv`: лемма + часть речи → своя лемма (знать NOUN → знать²), её смысл и корень в `sense_assignments.tsv` и `reviewed_derived_roots.tsv`; меняет сохранённую лемму, поднимай `CENSORLY_SPLITTER_VERSION` |
| вечерний разбор омонимов завтрашней статьи, 22:15 по Еревану (21:15 МСК) | `article/homonyms.py`, отчёт `censorly_homonyms`. Русские подписи в `data/homonym_senses.tsv` (это не reviewed-таблица: матчер по-прежнему читает `sense_assignments.tsv`). Выбор пишется в `CensorlySenseChoice` и накладывается на токены при чтении, если строка создана до 00:00 МСК дня статьи; в `task.tags` смысл не пишется и `CENSORLY_SPLITTER_VERSION` из-за этого не поднимается. Уверенный порог 0.8 временный, до разметки 150–200 предложений |
| омограф, который решает предложение («том», «г.», «кит.») | правило в `text/tokenize.py` + `TokenContext` в `lexical/context.py` |
| однобуквенное слово открыто как союз/предлог/частица, а это буква («А-76», «План Б», «ВКП(б)», «°С»), или наоборот закрыта служебная буква | `_close_letter_symbols` / `_close_initials` в `text/tokenize.py`; эффект на корпусе — `review.letter_audit` до и после |
| падежная форма имени лемматизирована не туда (Ливане → «ливана») | `data/fixed_readings.tsv` с `capitalized=yes`; строки без флага в статье не действуют, для строчных слов — `data/target_readings.tsv` |
| форма закрыта чтением-фамилией («арабов» → Арабов, «поляков») | `data/rejected_readings.tsv` |
| аббревиатура капсом прочитана как слово («ЛОВ» → лов, «ОТО» → предлог, «ОПЕК» → опека) | `_close_acronyms` в `text/tokenize.py`: капс 2–4 буквы (или длиннее с чтением `Abbr`), у которого pymorphy знает обычное слово, закрыт и открывается только своим написанием и связями `proper_names`; алиасы, метки и капс-фразы («ПИТЬЕВАЯ ВОДА») не трогает |
| сокращение не открывает полную форму | `data/aliases.tsv` (сокращение-омограф обычного слова туда не клади, только в `labels.tsv`) |

Чини семью целиком, а не одну пару. Отвергнутую семью запиши в
`data/rejected_opaque_roots.tsv` с причиной. Это память: `candidate_miner`
её больше не предложит.

## Инструменты

| Задача | Команда (`python -m games.puzzles.censorly.offline.tools.…`) |
|---|---|
| разбор пары | `review.explain_pair A B` или `--pairs-file` |
| однобуквенные слова: буква или служебное, с контекстом (diff двух прогонов; `--suspicious` — вероятные пропуски; `--db` через `with_rds.sh --raw` — сыгранные статьи) | `review.letter_audit --out /tmp/letters.tsv` (~20 с) |
| служебные пометки и остатки парсера в текстах статей (`[кем?]`, `[…]`, `₍₎`, `^(∘)`, `fcolon`; шаблоны в `article/junk.py`); `--corpus` — кэш корпуса, `--corpus --refetch before.tsv` — те же статьи текущим парсером, `--db` через `with_rds.sh --raw` — сыгранные | `review.junk_audit --corpus --out /tmp/junk.tsv` |
| метрика покрытия и дыры по трекам (`SUMMARY rooted_russian_tokens=…`) | `coverage_report --gaps /tmp/gaps.tsv` (~1 мин) |
| та же метрика на отложенной выборке (очереди её не читают) | `coverage_report --holdout` (~1 мин) |
| набор метрик: покрытие по группам слов на обоих корпусах, правильность по размеченным выборкам и по `bee.roots.json` | `metrics` (~5 мин, с `linked`); `metrics draw --per-group 30 --extra 100 --seed N` — новая выборка для разметки; `metrics orphans` — частые слова с корнем, которые ничто не открывает |
| пересобрать корпус приоритетов (`data/corpus_lemma_freq.tsv.gz`) | `corpus.build_corpus --size 1000` (~35 мин, кэш в `var/censorly_corpus/`) |
| лист ревью топ-пропусков по семьям (трек A) | `review_sheet --start 0 --count 150` (~2 мин) |
| пары «имя собственное ↔ прилагательное» (трек P) | `proper_queue --count 250 --tsv /tmp/p.tsv` (~5 мин) |
| корни по одному совпадению написания (трек E) | `fallback_audit --count 150 --tsv /tmp/e.tsv` (~1 мин) |
| семьи составных без корня (трек C) | `compound_queue --count 150 --tsv /tmp/c.tsv` (~1 мин) |
| лист ревью базовых слов вне словарей (трек B) | `absent_sheet /tmp/gaps.tsv --count 160` (~1 мин, gaps из `coverage_report`) |
| очереди кандидатов (opaque, authorization holes) | `candidate_miner --output-dir /tmp/miner` (~40 с) |
| смыслы, в которых слились разные значения: члены смысла по корню Тихонова, `!` чужой корень (кладбище в lay), `~` приставка срослась с корнем (со+держ); проверенную группу запиши `keep` в `data/sense_audit_reviewed.tsv`; `--db` через `with_rds.sh --raw` поднимает смыслы с живыми жалобами; `--sense sense:X` — один смысл целиком | `review.sense_audit --out /tmp/sense_audit.tsv` (~10 с) |
| слова одного кластера (семья + смысл, или голый остаток неразделённой семьи), которые Викисловарь не связывает «Родственными словами»: кусок вне главной компоненты — кандидат на сплит (сомнение в opinion, мочка в lock, голубь/голубой); `elsewhere=` — смыслы той же семьи, куда ведут его ссылки (слово лежит не там), `homonyms=` — омонимы с разным корнем; видит то, что `sense_audit` не может: омонимичный корень внутри семьи (моч³) и никогда не делённые семьи; много шума от коротких списков, проверенный кусок запиши `keep` в `data/sense_coherence_reviewed.tsv`; перед сплитом сверь `data/metrics/correctness_*.tsv`. `--checks` (их требует `test_censorly_lexical`): семья из ≥2 лемм без единого смысла (порог по корпусу снят 2026-12-11) — раздели или запиши одним значением в `data/sense_single_families.tsv`; «отрезанное прочтение» — смысл доходит до всех семей леммы, и если в одной из них ни у кого больше нет этого смысла, лемма теряет родню (выкупать с `sense:bathe` потерял купить): дай смысл родне, выбери одну семью в `reviewed_derived_roots.tsv` (+ `-` в `sense_assignments.tsv`), добавь второе прочтение или запиши в `data/sense_cut_readings.tsv` | `review.sense_coherence --out /tmp/coh.tsv` (~10 с); `--family 'кор¹'`, `--sense -`; `--checks` |
| аудит статьи до публикации: `root` — пары «догадка → слово статьи» через корень (догадки из `var/censorly_audit/player_guesses.tsv`, иначе топ корпуса; `--jev-root` судит каждую пару, промпт ещё не выбран); `reading` — форма со вторым чтением открывает всю лемму (оберег → берег); `rootless` — слова статьи без корня и похожие на них слова (Викисловарь, основа имени Проппа → Пропп, транслитерация Microsoft → майкрософт, часть составного физикохимик → физик, другое окончание Шане → Шань), `--jev-rootless` — один вызов Jev на слово, «должно открывать» при confidence ≥ 0.5. `lemma` — форма с несколькими леммами pymorphy, `--jev-lemma` спрашивает, какую из них значит предложение (промпт M2: в вариантах часть речи и sense из словаря); в отчёт попадает сохранённая лемма ≠ выбранной, только если у них разные структуры корней (мели: мелить → мель, сёл: сесть → село, суда: суд → судно), а грамматические варианты (больший/большой) отсеиваются. Ответ леммы идёт в вопрос о корне: Jev спрашивают о значении в предложении, а чтение, через которое открыла догадка, показано как «как частить» (часто → «чащу»: омограф открывает чужое значение). Пары, сработавшие на одной записи словаря (`cause`: sense, иначе семья), сгруппированы. Ответы Jev кэшируются в `var/censorly_audit/jev_*.tsv`. Пары через корень Jev судит без контекста промптом C2bx (выбран 2026-12-11 на 888 хороших и 188 плохих парах из `correctness_*.tsv` и исправленных жалоб: AUC 0.89; порог `ROOT_FLAG` = 2% ложных тревог). В проде то же самое делает `article/audit.py`, но без вопроса M2 (`jev_lemma=False`): чтение леммы уже наложено отчётом омонимов в 22:15. Кнопка 🔍 в расписании консоли и тик в 22:30 по Еревану (21:30 МСК) для завтрашней статьи, отчёт в админ-чат с кнопками «N ✅ норм / N 🔧 чинить» на группу, решение в `CensorlyAuditGroup`, решённые пары в следующие отчёты не попадают; очередь «чинить»: `review.article_audit --decisions fix` (на проде через `scripts/with_rds.sh`); весь отчёт за последние N дней, включая разделы без кнопок (слова без корня — `rootless`, второе чтение — `reading:<лемма>`), — `review.article_audit --stored N`; ответы Jev в таблице `CensorlyJudgeVerdict`. Офлайн-флаг `--jev-lemma` остаётся | `review.article_audit --article-title X --jev-root --jev-rootless --jev-lemma --out /tmp/audit` (~2 мин и $0.1 на холодном кэше, ~20 с на тёплом) |
| открывающие пары статьи | `candidates.article_candidates` |
| пропущенные открытия статьи | `candidates.near_miss_candidates` |
| Wiktionary: вердикт и гнёзда по каждой дыре | `wiktionary.compare --gaps-out /tmp/wk.tsv` (~1 мин) |

Данные `dictionaries/wiktionary_*` (сегментации, гнёзда `родств:*`,
«Родственные слова») пока читают только офлайн-тулы, runtime их не
трогает. Пересобираются из дампа командой
`python -I …/offline/tools/wiktionary/extract.py` (~15 мин, дамп в
`var/wiktionary/`). Гнездо — это этимологическое свидетельство, а не
игровая семья: в `родств:вид` попадает и «завидный».

Каждый запуск тратит около 10 с на `django.setup` и сборку банка. Пары
собирай в `--pairs-file`, а не гоняй по одной.

## Что runtime читает из `data/`

Ровно то, что перечислено в `lexical/reviewed/__init__.py` (каталог
`ReviewedTable`), плюс `dictionaries/*` через `lexical/sources/`.
`adverb_bases.tsv` генерирует `adverb_rule`. Остальные TSV и TXT — ревью-очереди
или память тулов; их изменение не влияет на игру. Новую таблицу для игры
добавляй только в этот каталог.

## Тесты

```bash
INTEROVES_TEST_DB_PATH=/tmp/<свой>.sqlite3 ./run_tests.sh \
  games.tests.test_censorly_roots games.tests.test_censorly_lexical \
  games.tests.test_censorly_semantics games.tests.test_censorly \
  games.tests.test_censorly_abbreviations games.tests.test_censorly_eponyms
```

С 2026-11-06 набор зелёный: любое падение считай своим. Если тест
`test_semantic_structures_always_have_a_root_component` назвал лемму, значит
в `data/sense_assignments.tsv` попало слово без корня ни в одном словаре. Проверь
его через `explain_pair` и pymorphy, и либо убери слово (так было с
«западок»: его нет ни в одном словаре, pymorphy видит только «западкий»),
либо дай ему корень.
