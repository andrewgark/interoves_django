import json
import math
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from games.daily.difficulty.core import (
    _censored_median,
    _public_context,
    aggregate_actor_results,
    blend_difficulty_ratios,
    calculate_game_difficulty,
    calculate_observed_metrics,
    difficulty_refresh_interval,
    ensure_daily_difficulty_row,
    ensure_recent_difficulty_rows,
    get_cached_game_difficulties,
    get_game_difficulty,
    historical_norm,
    is_difficulty_refresh_due,
    mark_game_difficulty_changed,
    observe_actor_results,
    paired_difficulty_ratios,
    persist_difficulty_snapshot,
    rank_rating,
    rate_difficulty_metrics,
    ratio_score,
    refresh_due_daily_difficulties,
    refresh_historical_norm,
    refresh_interval_for_age,
    restar_game_snapshots,
    retry_delay_for_fail_count,
    star_cutoffs,
    stars_for_rating,
)
from games.daily.difficulty.refresh import (
    ClaimedDifficultyRefresh,
    claim_due_daily_difficulties,
    refresh_claimed_difficulty,
    repair_daily_difficulty_queue,
    run_daily_difficulty_refresh,
    run_minute_difficulty_refresh,
)
from games.daily.page.section import MOSCOW
from games.models import (
    Attempt,
    CheckerType,
    DailyDifficultyActorResult,
    DailyDifficultyQueueStatus,
    DailyGameDifficulty,
    Game,
    GameDifficultyNorm,
    GameTaskGroup,
    HTMLPage,
    Project,
    RandomCensorlyGame,
    Task,
    TaskGroup,
)


def _write_snapshot(placement, **defaults):
    DailyGameDifficulty.objects.update_or_create(placement=placement, defaults=defaults)
    return DailyGameDifficulty.objects.get(placement=placement)


def _metrics(**overrides):
    values = {
        'n': 100,
        'median_time': 100.0,
        'median_errors': 3.0,
        'help_rate': 0.20,
        'unfinished_rate': 0.20,
        'completed_n': 90,
        'unfinished_denominator': 100,
        'error_available': True,
    }
    values.update(overrides)
    return values


def _norm(**overrides):
    values = {
        'median_time': 100.0,
        'median_errors': 3.0,
        'help_rate': 0.20,
        'unfinished_rate': 0.20,
        'sources': {},
    }
    values.update(overrides)
    return values


class DifficultyScoringTests(SimpleTestCase):
    def test_n_below_five_is_not_public(self):
        rating = rate_difficulty_metrics('ladder', _metrics(n=4), _norm())
        result = {'n': 4, **rating}
        self.assertFalse(result['is_visible'])
        self.assertIsNone(_public_context(result))

    def test_n_five_shrinks_extreme_rating_to_three(self):
        rating = rate_difficulty_metrics(
            'ladder',
            _metrics(n=5, median_time=1000, median_errors=100, help_rate=1, unfinished_rate=1),
            _norm(),
        )
        self.assertEqual(rating['raw_rating'], 5)
        self.assertEqual(rating['adjusted_rating'], 4)
        self.assertTrue(rating['is_preliminary'])
        self.assertEqual(rating['stars'], 4)

    def test_fast_simple_game_gets_low_rating(self):
        rating = rate_difficulty_metrics(
            'ladder',
            _metrics(median_time=10, median_errors=0, help_rate=0, unfinished_rate=0),
            _norm(median_errors=5),
        )
        self.assertLess(rating['adjusted_rating'], 1.2)
        self.assertEqual(rating['stars'], 1)

    def test_slow_error_prone_game_gets_high_rating(self):
        rating = rate_difficulty_metrics(
            'alphabetty',
            _metrics(median_time=500, median_errors=20, help_rate=0.8, unfinished_rate=0.8),
            _norm(),
        )
        self.assertGreater(rating['adjusted_rating'], 4.8)
        self.assertEqual(rating['stars'], 5)

    def test_missing_component_is_removed_and_weights_are_renormalized(self):
        metrics = _metrics(median_errors=None, error_available=False)
        rating = rate_difficulty_metrics('salad', metrics, _norm(median_errors=None))
        self.assertNotIn('errors', rating['weights'])
        self.assertAlmostEqual(sum(rating['weights'].values()), 1.0)
        self.assertEqual(set(rating['weights']), {'time', 'help', 'unfinished'})

    def test_preliminary_status_ends_at_ten(self):
        self.assertTrue(rate_difficulty_metrics('ladder', _metrics(n=9), _norm())['is_preliminary'])
        self.assertFalse(rate_difficulty_metrics('ladder', _metrics(n=10), _norm())['is_preliminary'])

    def test_adjusted_value_is_always_in_range(self):
        for n in (0, 1, 5, 10, 100000):
            rating = rate_difficulty_metrics('ladder', _metrics(n=n), _norm())
            self.assertGreaterEqual(rating['adjusted_rating'], 1)
            self.assertLessEqual(rating['adjusted_rating'], 5)
            self.assertGreaterEqual(rating['stars'], 1)
            self.assertLessEqual(rating['stars'], 5)

    def test_public_context_uses_ui_label_and_five_brain_icons(self):
        context = _public_context({
            'n': 20,
            'stars': 2,
            'is_visible': True,
            'is_preliminary': False,
        })

        self.assertEqual(context['label'], 'Простая')
        self.assertEqual(
            context['tooltip'],
            'Сложность: Простая',
        )
        self.assertEqual(context['aria_label'], 'Сложность: 2 из 5 — простая.')
        self.assertEqual(context['star_slots'], [True, True, False, False, False])

        html = render_to_string(
            'site/partials/difficulty_badge.html',
            {'difficulty': context},
        )
        self.assertIn(
            'data-tooltip="Сложность: Простая"',
            html,
        )
        self.assertIn('aria-label="Сложность: 2 из 5 — простая."', html)
        self.assertIn(
            '<span class="new-difficulty__brains" aria-hidden="true">', html,
        )
        self.assertEqual(html.count('class="ph-fill ph-brain"'), 2)
        self.assertEqual(
            html.count('class="ph ph-brain new-difficulty__brain--empty"'), 3,
        )
        # Five brains plus the one of the narrow-screen «🧠2» variant.
        self.assertEqual(html.count('ph-brain'), 6)
        self.assertIn('new-difficulty__compact-icon"></i>2</span>', html)

    def test_preliminary_brain_difficulty_keeps_state_without_extra_tooltip(self):
        context = _public_context({
            'n': 7,
            'stars': 4,
            'is_visible': True,
            'is_preliminary': True,
        })

        html = render_to_string(
            'site/partials/difficulty_badge.html',
            {'difficulty': context},
        )

        self.assertIsNone(context['tooltip'])
        self.assertEqual(
            context['aria_label'],
            'Сложность: 4 из 5 — сложная. '
            'Предварительная оценка.',
        )
        self.assertNotIn('предварительно', html)
        self.assertNotIn('title=', html)
        self.assertEqual(html.count('ph-brain'), 6)


def _actor_row(actor, **overrides):
    row = {
        'actor': actor,
        'completed': True,
        'abandoned': False,
        'time_seconds': 100.0,
        'attempts': None,
        'errors': 1,
        'used_help': False,
        'unfinished': False,
    }
    row.update(overrides)
    return row


class DifficultyStarQuantileTests(SimpleTestCase):
    def test_short_history_keeps_rounded_absolute_stars(self):
        self.assertIsNone(star_cutoffs([3.0] * 19))
        self.assertEqual(stars_for_rating(4.38, None), 4)
        self.assertEqual(stars_for_rating(4.5, None), 5)

    def test_stars_split_history_ten_twenty_forty_twenty_ten(self):
        ratings = [1.0 + index * 0.1 for index in range(31)]
        cutoffs = star_cutoffs(ratings)
        stars = [stars_for_rating(rating, cutoffs) for rating in ratings]
        self.assertEqual([stars.count(level) for level in range(1, 6)], [3, 6, 12, 6, 4])

    def test_compressed_game_still_reaches_five_stars(self):
        # Censorly-like history: nothing ever rounds to five absolute stars.
        ratings = [2.0 + index * 0.08 for index in range(30)]
        cutoffs = star_cutoffs(ratings)
        self.assertEqual(stars_for_rating(max(ratings), cutoffs), 5)
        self.assertEqual(stars_for_rating(min(ratings), cutoffs), 1)

    def test_rating_uses_cutoffs_from_norm(self):
        metrics = _metrics(median_time=150)
        absolute = rate_difficulty_metrics('ladder', metrics, _norm())
        ranked = rate_difficulty_metrics(
            'ladder', metrics, _norm(star_cutoffs=[1.0, 1.5, 2.0, 2.5]),
        )
        self.assertEqual(ranked['adjusted_rating'], absolute['adjusted_rating'])
        self.assertEqual(ranked['stars'], 5)


class ContinuousRatioScoreTests(SimpleTestCase):
    def test_rounding_reproduces_former_buckets(self):
        bounds = (0.50, 0.80, 1.25, 2.00)
        for ratio, bucket in ((0.3, 1), (0.6, 2), (1.0, 3), (1.5, 4), (3.0, 5)):
            self.assertEqual(round(ratio_score(ratio, bounds)), bucket, ratio)

    def test_score_is_monotonic_and_clamped(self):
        bounds = (0.50, 0.80, 1.25, 2.00)
        ratios = [0.05, 0.4, 0.5, 0.7, 1.0, 1.1, 1.6, 2.0, 2.5, 50]
        scores = [ratio_score(ratio, bounds) for ratio in ratios]
        self.assertEqual(scores, sorted(scores))
        self.assertEqual((scores[0], scores[-1]), (1.0, 5.0))
        self.assertAlmostEqual(ratio_score(1.0, bounds), 3.0)
        self.assertLess(ratio_score(1.6, bounds), ratio_score(1.9, bounds))


class UnclampedSaladRankTests(SimpleTestCase):
    def _rating(self, game_id, seconds, *, n=300, **norm):
        return rate_difficulty_metrics(
            game_id,
            _metrics(n=n, median_time=seconds, help_rate=0.0, unfinished_rate=0.0),
            _norm(median_time=200, help_rate=0.5, unfinished_rate=0.5, **norm),
        )

    def test_salad_tells_very_easy_editions_apart(self):
        # Both sit at the bottom of the public scale; more players used to
        # make the slower one look easier.
        slower, faster = self._rating('salad', 60, n=600), self._rating('salad', 25, n=200)
        self.assertLess(slower['adjusted_rating'], faster['adjusted_rating'])
        self.assertGreater(rank_rating('salad', slower), rank_rating('salad', faster))

    def test_salad_stars_follow_the_unclamped_rank(self):
        rank = rank_rating('salad', self._rating('salad', 60))
        self.assertLess(rank, 1.0)
        above = self._rating('salad', 60, star_cutoffs=[rank - 0.1, 2.0, 3.0, 4.0])
        below = self._rating('salad', 60, star_cutoffs=[rank + 0.1, 2.0, 3.0, 4.0])
        self.assertEqual((above['stars'], below['stars']), (2, 1))

    def test_other_games_and_payloads_without_ratios_keep_the_rating(self):
        ladder = self._rating('ladder', 25)
        self.assertEqual(rank_rating('ladder', ladder), ladder['adjusted_rating'])
        self.assertEqual(rank_rating('salad', {'adjusted_rating': 1.2}), 1.2)
        self.assertIsNone(rank_rating('salad', {}))


class CensoredAttemptsTests(SimpleTestCase):
    def _row(self, attempts, *, completed=True, abandoned=False):
        return {
            'actor': 'a', 'completed': completed, 'abandoned': abandoned,
            'time_seconds': 60.0, 'attempts': attempts, 'errors': 0,
            'used_help': False, 'unfinished': not completed,
        }

    def test_quitters_do_not_pull_attempts_down(self):
        rows = [self._row(30), self._row(40)] + [
            self._row(3, completed=False, abandoned=True) for _ in range(3)
        ]
        metrics = aggregate_actor_results('censorly', rows)
        self.assertTrue(metrics['median_attempts_censored'])
        self.assertEqual(metrics['median_attempts'], 40)

    def test_solved_edition_keeps_plain_median(self):
        metrics = aggregate_actor_results('censorly', [self._row(10), self._row(20), self._row(30)])
        self.assertFalse(metrics['median_attempts_censored'])
        self.assertEqual(metrics['median_attempts'], 20)

    def test_censored_attempts_below_norm_say_nothing(self):
        rating = rate_difficulty_metrics(
            'censorly',
            _metrics(median_attempts=3, median_attempts_censored=True),
            _norm(median_attempts=10),
        )
        self.assertIsNone(rating['ratios']['attempts'])
        self.assertNotIn('attempts', rating['weights'])

    def test_paired_attempts_count_quitters_as_harder(self):
        history = [
            {'completed': True, 'abandoned': False, 'time_seconds': 60, 'attempts': 10,
             'errors': 0, 'used_help': False, 'unfinished': False}
            for _ in range(3)
        ]
        rows = [dict(self._row(4, completed=False, abandoned=True), actor=str(index)) for index in range(3)]
        rows.append(dict(self._row(10), actor='3'))
        paired = paired_difficulty_ratios(rows, {str(index): history for index in range(4)})
        self.assertIsNotNone(paired['ratios']['attempts'])
        self.assertGreaterEqual(paired['ratios']['attempts'], 1.0)
        self.assertEqual(paired['n']['attempts'], 4)


class DifficultyCensoringTests(SimpleTestCase):
    def test_censored_median_matches_plain_median_when_everyone_solved(self):
        self.assertEqual(_censored_median([(10, True), (20, True)]), (15.0, True))

    def test_players_still_playing_push_the_median_up(self):
        median, reached = _censored_median([(100, True), (400, False), (500, False)])
        self.assertFalse(reached)
        self.assertEqual(median, 500)

    def test_abandoned_players_never_reach_the_finish(self):
        observations = [(100, True), (200, True), (math.inf, False), (math.inf, False)]
        self.assertEqual(_censored_median(observations), (200.0, True))

    def test_lower_bound_below_the_norm_says_nothing_about_time(self):
        rating = rate_difficulty_metrics(
            'ladder',
            _metrics(n=20, median_time=50, median_time_censored=True),
            _norm(),
        )
        self.assertIsNone(rating['scores']['time'])

    def test_lower_bound_above_the_norm_already_reads_as_hard(self):
        rating = rate_difficulty_metrics(
            'salad',
            _metrics(n=20, median_time=420, median_time_censored=True, unfinished_rate=None),
            _norm(),
        )
        self.assertEqual(rating['scores']['time'], 5)
        self.assertTrue(rating['is_visible'])

    def test_hints_alone_do_not_publish_a_rating(self):
        rating = rate_difficulty_metrics(
            'salad',
            _metrics(n=12, median_time=None, unfinished_rate=None, help_rate=0.0),
            _norm(),
        )
        self.assertFalse(rating['is_visible'])
        self.assertFalse(rating['is_preliminary'])


class PairedDifficultyTests(SimpleTestCase):
    def test_strong_players_slower_than_usual_make_a_hard_ratio(self):
        rows = [_actor_row('user:{}'.format(index), time_seconds=120.0) for index in range(6)]
        histories = {row['actor']: [_actor_row(row['actor'], time_seconds=60.0)] * 3 for row in rows}

        paired = paired_difficulty_ratios(rows, histories)

        self.assertAlmostEqual(paired['ratios']['time'], 2.0)
        self.assertEqual(paired['n']['time'], 6)
        self.assertAlmostEqual(paired['ratios']['errors'], 1.0)

    def test_newcomers_are_left_to_the_classic_ratio(self):
        rows = [_actor_row('anon:new')]
        paired = paired_difficulty_ratios(rows, {'anon:new': [_actor_row('anon:new')] * 2})

        ratios, weights = blend_difficulty_ratios({'time': 0.6}, paired)

        self.assertEqual(paired['n']['time'], 0)
        self.assertEqual(ratios['time'], 0.6)
        self.assertEqual(weights['time'], 0.0)

    def test_blend_weight_grows_with_returning_players(self):
        ratios, weights = blend_difficulty_ratios(
            {'time': 0.5},
            {'ratios': {'time': 2.0}, 'n': {'time': 10}},
        )
        self.assertAlmostEqual(weights['time'], 0.5)
        self.assertAlmostEqual(ratios['time'], 1.0)

    def test_players_who_gave_up_count_as_slower_than_usual(self):
        rows = [_actor_row('user:1', time_seconds=60.0)] + [
            _actor_row(
                'user:{}'.format(index),
                completed=False, abandoned=True, time_seconds=30.0, unfinished=True,
            )
            for index in (2, 3)
        ]
        histories = {row['actor']: [_actor_row(row['actor'], time_seconds=60.0)] * 3 for row in rows}

        paired = paired_difficulty_ratios(rows, histories)

        self.assertGreaterEqual(paired['ratios']['time'], 1.0)
        self.assertGreater(paired['ratios']['unfinished'], 2.0)


class DifficultyObservationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.project, _ = Project.objects.get_or_create(id='difficulty-tests')
        cls.checker, _ = CheckerType.objects.get_or_create(id='raddle')
        cls.game, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Difficulty ladder',
                'author': 'test',
                'project': cls.project,
                'is_tournament': False,
                'requires_ticket': False,
            },
        )
        cls.group = TaskGroup.objects.create(label='difficulty ladder')
        cls.placement = GameTaskGroup.objects.create(
            game=cls.game,
            task_group=cls.group,
            number='9991',
            name='Difficulty ladder #1',
        )
        with patch('games.realtime.track_compat.track_task_change'):
            cls.task = Task.objects.create(
                task_group=cls.group,
                number='1',
                task_type='raddle',
                checker=cls.checker,
                checker_data=json.dumps({
                    'lengths': [3, 3, 3],
                    'hints': ['a', 'b'],
                    'words': ['AAA', 'BBB', 'CCC'],
                }),
            )

    def _attempt(self, anon_key, when, word, status):
        attempt = Attempt.manager.create(
            anon_key=anon_key,
            task=self.task,
            game=self.game,
            task_revision=self.task.attempt_revision,
            text=json.dumps({'word_index': 1, 'word': word}),
            status=status,
            points=0,
            state=json.dumps({'solved_indices': [0, 1, 2] if status == 'Ok' else [0, 2]}),
        )
        Attempt.manager.filter(pk=attempt.pk).update(time=when)
        attempt.time = when
        return attempt

    def test_many_attempts_from_one_actor_are_one_observation(self):
        base = timezone.now() - timedelta(hours=2)
        for index in range(5):
            self._attempt('same-player', base + timedelta(seconds=index), 'XXX', 'Wrong')

        metrics = calculate_observed_metrics(self.placement, now=timezone.now())

        self.assertEqual(metrics['n'], 1)
        self.assertEqual(metrics['median_errors'], 5)

    def test_long_pause_is_capped_and_does_not_break_median(self):
        base = timezone.now() - timedelta(days=1)
        for actor, seconds in (('p1', 10), ('p2', 20), ('p3', 4 * 60 * 60)):
            self._attempt(actor, base, 'XXX', 'Wrong')
            self._attempt(actor, base + timedelta(seconds=seconds), 'BBB', 'Ok')

        metrics = calculate_observed_metrics(self.placement, now=timezone.now())

        self.assertEqual(metrics['n'], 3)
        self.assertEqual(metrics['median_time'], 20)
        self.assertEqual(metrics['median_errors'], 1)

    def test_attempts_before_a_task_edit_still_count(self):
        base = timezone.now() - timedelta(hours=2)
        early = self._attempt('early-player', base, 'XXX', 'Wrong')
        solved = self._attempt('early-player', base + timedelta(seconds=40), 'BBB', 'Ok')
        Attempt.manager.filter(pk__in=[early.pk, solved.pk]).update(task_revision=uuid.uuid4())
        self._attempt('late-player', base + timedelta(minutes=50), 'XXX', 'Wrong')
        self._attempt('late-player', base + timedelta(minutes=51), 'BBB', 'Ok')

        metrics = calculate_observed_metrics(self.placement, now=timezone.now())

        self.assertEqual(metrics['n'], 2)
        self.assertEqual(metrics['median_time'], 50)

    def test_player_is_judged_on_the_revision_they_solved(self):
        base = timezone.now() - timedelta(hours=2)
        before_edit = [
            self._attempt('reviser', base, 'XXX', 'Wrong'),
            self._attempt('reviser', base + timedelta(seconds=10), 'XXX', 'Wrong'),
            self._attempt('reviser', base + timedelta(seconds=30), 'BBB', 'Ok'),
        ]
        Attempt.manager.filter(pk__in=[a.pk for a in before_edit]).update(task_revision=uuid.uuid4())
        self._attempt('reviser', base + timedelta(minutes=10), 'XXX', 'Wrong')

        rows = observe_actor_results(self.placement, now=timezone.now())

        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['completed'])
        self.assertEqual(rows[0]['time_seconds'], 30)
        self.assertEqual(rows[0]['errors'], 2)

    def test_players_still_playing_make_a_fresh_edition_look_slow(self):
        now = timezone.now()
        for index in range(6):
            self._attempt('playing-{}'.format(index), now - timedelta(minutes=7), 'XXX', 'Wrong')
        self._attempt('fast-solver', now - timedelta(minutes=6), 'XXX', 'Wrong')
        self._attempt('fast-solver', now - timedelta(minutes=5), 'BBB', 'Ok')

        metrics = calculate_observed_metrics(self.placement, now=now)

        self.assertEqual(metrics['completed_n'], 1)
        self.assertTrue(metrics['median_time_censored'])
        self.assertAlmostEqual(metrics['median_time'], 420, delta=1)
        # A quick early solver must not read as "nobody leaves it unfinished".
        self.assertIsNone(metrics['unfinished_rate'])
        self.assertIsNone(metrics['help_rate'])

    def test_rating_compares_returning_players_with_their_history(self):
        now = timezone.now()
        published_at = now - timedelta(hours=3)
        GameDifficultyNorm.objects.update_or_create(
            game_id='ladder',
            defaults={
                'typical_time': 200.0,
                'typical_errors': 1.0,
                'typical_help_rate': 0.1,
                'typical_unfinished_rate': 0.1,
                'calculated_at': now,
                'version': 1,
            },
        )
        keys = ['fan-{}'.format(index) for index in range(12)]
        # Four, since the lowest-numbered one is the debut and is no baseline.
        for edition in range(4):
            past = GameTaskGroup.objects.create(
                game=self.game,
                task_group=TaskGroup.objects.create(label='history {}'.format(edition)),
                number=str(9970 + edition),
                name='History {}'.format(edition),
            )
            DailyDifficultyActorResult.objects.bulk_create([
                DailyDifficultyActorResult(
                    placement=past,
                    game_id='ladder',
                    published_at=published_at - timedelta(days=edition + 1),
                    actor='anon:{}'.format(key),
                    completed=True,
                    time_seconds=60.0,
                    errors=1,
                    unfinished=False,
                )
                for key in keys
            ])
        base = now - timedelta(hours=2)
        for key in keys:
            self._attempt(key, base, 'XXX', 'Wrong')
            self._attempt(key, base + timedelta(seconds=120), 'BBB', 'Ok')

        with patch('games.daily.difficulty.core.published_at_for_placement', return_value=published_at):
            result = calculate_game_difficulty(self.placement, now=now, save=True)

        self.assertAlmostEqual(result['ratios_classic']['time'], 0.6)
        self.assertAlmostEqual(result['ratios_paired']['time'], 2.0)
        self.assertEqual(result['paired_n']['time'], 12)
        self.assertGreater(result['ratios']['time'], result['ratios_classic']['time'])
        self.assertNotIn('actor_rows', result)
        stored = DailyDifficultyActorResult.objects.filter(placement=self.placement)
        self.assertEqual(stored.count(), 12)
        self.assertEqual(set(stored.values_list('published_at', flat=True)), {published_at})
        self.assertNotIn('actor_rows', DailyGameDifficulty.objects.get(placement=self.placement).payload)

    def test_task_edit_wakes_a_published_edition(self):
        now = timezone.now()
        snapshot = _write_snapshot(
            self.placement,
            dirty=False,
            published_at=now - timedelta(days=2),
            calculated_at=now - timedelta(minutes=5),
            refresh_not_before=now + timedelta(hours=2),
        )

        with patch('games.realtime.track_compat.track_task_change'), self.captureOnCommitCallbacks(execute=True):
            self.task.save()

        snapshot.refresh_from_db()
        self.assertTrue(snapshot.dirty)
        self.assertIsNotNone(snapshot.content_changed_at)
        self.assertLessEqual(snapshot.refresh_not_before, timezone.now())

    def test_cached_contexts_include_only_visible_difficulties(self):
        visible = {
            'n': 12,
            'stars': 4,
            'is_visible': True,
            'is_preliminary': False,
        }
        _write_snapshot(
            self.placement,
            n=12,
            stars=4,
            payload=visible,
        )

        contexts = get_cached_game_difficulties([self.placement])

        self.assertEqual(
            contexts[self.placement.pk]['tooltip'],
            'Сложность: Сложная',
        )

    def test_cached_contexts_use_stars_column_when_payload_omits_visibility(self):
        _write_snapshot(
            self.placement,
            n=12,
            stars=4,
            payload={'n': 12, 'metrics': {}},
        )

        contexts = get_cached_game_difficulties([self.placement])

        self.assertEqual(
            contexts[self.placement.pk]['tooltip'],
            'Сложность: Сложная',
        )
        self.assertEqual(contexts[self.placement.pk]['star_slots'], [True, True, True, True, False])

    def test_page_reads_do_not_calculate_missing_snapshots(self):
        DailyGameDifficulty.objects.filter(placement=self.placement).delete()
        with patch('games.daily.difficulty.core.calculate_game_difficulty') as calc:
            self.assertEqual(get_cached_game_difficulties([self.placement]), {})
            self.assertIsNone(get_game_difficulty(self.placement))
        calc.assert_not_called()

    def test_refresh_interval_decays_with_age(self):
        self.assertEqual(refresh_interval_for_age(timedelta(minutes=20)), timedelta(minutes=1))
        self.assertEqual(refresh_interval_for_age(timedelta(hours=1)), timedelta(minutes=10))
        self.assertEqual(refresh_interval_for_age(timedelta(hours=10)), timedelta(minutes=30))
        self.assertEqual(refresh_interval_for_age(timedelta(days=2)), timedelta(hours=2))
        self.assertEqual(refresh_interval_for_age(timedelta(days=5)), timedelta(hours=6))
        self.assertEqual(refresh_interval_for_age(timedelta(days=10)), timedelta(hours=24))
        self.assertEqual(refresh_interval_for_age(timedelta(days=40)), timedelta(days=7))
        now = timezone.now()
        self.assertEqual(
            difficulty_refresh_interval(now - timedelta(hours=1), now),
            timedelta(minutes=10),
        )
        self.assertEqual(difficulty_refresh_interval(None, now), timedelta(days=7))

    def test_task_edit_restarts_fast_refresh_cadence(self):
        now = timezone.now()
        published_at = now - timedelta(days=2)
        self.assertEqual(difficulty_refresh_interval(published_at, now), timedelta(hours=2))
        self.assertEqual(
            difficulty_refresh_interval(published_at, now, changed_at=now - timedelta(minutes=5)),
            timedelta(minutes=1),
        )

    def test_fresh_snapshot_is_not_due(self):
        now = timezone.now()
        snapshot = _write_snapshot(
            self.placement,
            n=12,
            stars=3,
            payload={'n': 12, 'stars': 3, 'is_visible': True},
            calculated_at=now,
            dirty=False,
            data_revision=1,
            calculated_revision=1,
            refresh_not_before=now + timedelta(minutes=5),
        )
        self.assertFalse(is_difficulty_refresh_due(self.placement, snapshot, now=now))

    def test_missing_snapshot_is_not_due(self):
        self.assertFalse(is_difficulty_refresh_due(self.placement, None, now=timezone.now()))

    def test_refresh_due_rebuilds_dirty_snapshot(self):
        now = timezone.now()
        _write_snapshot(
            self.placement,
            n=0,
            dirty=True,
            data_revision=1,
            calculated_revision=0,
            refresh_not_before=now,
            published_at=now - timedelta(hours=1),
        )
        visible = {
            'game_id': 'ladder',
            'placement_id': self.placement.pk,
            'number': self.placement.number,
            'n': 20,
            'stars': 2,
            'is_visible': True,
            'is_preliminary': False,
            'metrics': {},
        }
        with patch(
            'games.daily.difficulty.refresh.calculate_game_difficulty', return_value=visible,
        ) as calc:
            results = refresh_due_daily_difficulties(
                now=now,
                limit=10,
                game_ids=('ladder',),
            )
        calc.assert_called()
        self.assertTrue(any(row['placement_id'] == self.placement.pk for row in results))

    def test_live_task_card_keeps_difficulty_badge(self):
        _write_snapshot(
            self.placement,
            n=12,
            stars=4,
            payload={
                'n': 12,
                'stars': 4,
                'is_visible': True,
                'is_preliminary': False,
            },
        )
        HTMLPage.objects.get_or_create(name='Правила Десяточки', defaults={'html': ''})
        HTMLPage.objects.get_or_create(name='Правила турнирного режима', defaults={'html': ''})
        HTMLPage.objects.get_or_create(name='Правила тренировочного режима', defaults={'html': ''})

        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        from games.site.views.game.render import render_new_ui_task_card_html
        html = render_new_ui_task_card_html(
            request, self.task, None, 'general', anon_key='anon_test', game=self.game,
        )

        self.assertIn('new-difficulty', html)
        self.assertIn(
            'data-tooltip="Сложность: Сложная"',
            html,
        )
        self.assertEqual(html.count('class="ph-fill ph-brain"'), 4)
        self.assertEqual(html.count('ph-brain'), 6)
        aside_at = html.find('new-proportions-compact-bar__aside')
        difficulty_at = html.find('new-difficulty')
        self.assertNotEqual(aside_at, -1)
        self.assertLess(aside_at, difficulty_at)
        # Daily single-task votes stay in the meta bar, after the difficulty badge.
        self.assertLess(difficulty_at, html.find('data-vote'))


class CensorlyDifficultyObservationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.project, _ = Project.objects.get_or_create(id='sections')
        cls.checker, _ = CheckerType.objects.get_or_create(id='censorly')
        cls.game, _ = Game.objects.get_or_create(
            id='censorly',
            defaults={
                'name': 'Censorly', 'author': 'test', 'project': cls.project,
                'is_tournament': False, 'requires_ticket': False,
            },
        )
        cls.group = TaskGroup.objects.create(label='difficulty censorly daily')
        cls.task = cls._task(cls.group, 'daily')
        cls.placement = GameTaskGroup.objects.create(
            game=cls.game, task_group=cls.group, number='9981', name='Daily Censorly',
        )

        cls.random_group = TaskGroup.objects.create(label='difficulty censorly random')
        cls.random_task = cls._task(cls.random_group, 'random')
        RandomCensorlyGame.objects.create(
            wiki_title='Random difficulty article',
            share_hash='difficulty-random-cz',
            task_group=cls.random_group,
        )
        cls.random_placement = GameTaskGroup.objects.create(
            game=cls.game,
            task_group=cls.random_group,
            number='difficulty-random-cz',
            name='Random difficulty article',
            share_hash='difficulty-random-cz',
        )

    @classmethod
    def _task(cls, group, suffix):
        with patch('games.realtime.track_compat.track_task_change'):
            return Task.objects.create(
                task_group=group,
                number='1',
                task_type='censorly',
                checker=cls.checker,
                answer='Москва',
            )

    def test_word_inputs_errors_hints_and_time_are_observed_separately(self):
        first = timezone.now() - timedelta(hours=2)
        entries = (
            ('столица', 'Wrong', 0),
            ('россия', 'Partial', 5),
            ('#hint:москва', 'Partial', 10),
            ('москва', 'Ok', 20),
        )
        for text, status, offset in entries:
            attempt = Attempt.manager.create(
                anon_key='difficulty-censorly-player',
                task=self.task,
                game=self.game,
                task_revision=self.task.attempt_revision,
                text=text,
                status=status,
                state='{}',
            )
            Attempt.manager.filter(pk=attempt.pk).update(
                time=first + timedelta(seconds=offset),
            )

        metrics = calculate_observed_metrics(self.placement, now=timezone.now())

        self.assertEqual(metrics['n'], 1)
        self.assertEqual(metrics['median_attempts'], 3)
        self.assertEqual(metrics['median_errors'], 1)
        self.assertEqual(metrics['help_rate'], 1)
        self.assertEqual(metrics['median_time'], 20)

    def test_random_censorly_placements_do_not_enter_daily_difficulty(self):
        from games.daily.difficulty.core import _supported_placements

        self.assertIsNone(ensure_daily_difficulty_row(self.random_placement))
        self.assertNotIn(
            self.random_placement.pk,
            {row.pk for row in _supported_placements(game_ids=('censorly',))},
        )
        self.assertEqual(get_cached_game_difficulties([self.random_placement]), {})

    def test_schedule_slot_of_a_former_random_game_is_rated(self):
        # Early accepted Цензурка offers renumbered the random game's own link
        # into the schedule and kept its RandomCensorlyGame row (prod №37).
        from games.daily.difficulty.core import _supported_placements

        GameTaskGroup.objects.filter(pk=self.random_placement.pk).update(number='9982')
        slot = GameTaskGroup.objects.get(pk=self.random_placement.pk)

        self.assertFalse(slot.is_random_game_link())
        self.assertIsNotNone(ensure_daily_difficulty_row(slot))
        self.assertIn(
            slot.pk,
            {row.pk for row in _supported_placements(game_ids=('censorly',))},
        )

    def test_deferred_editions_get_no_difficulty_row(self):
        from games.daily.difficulty.core import _supported_placements, prune_deferred_difficulty_rows

        parked = GameTaskGroup.objects.create(
            game=self.random_placement.game,
            task_group=TaskGroup.objects.create(label='censorly-parked'),
            number='890031', name='parked', is_deferred=True,
        )
        self.assertIsNone(ensure_daily_difficulty_row(parked))
        self.assertNotIn(parked.pk, {row.pk for row in _supported_placements(game_ids=('censorly',))})
        DailyGameDifficulty.objects.create(placement=parked, n=0)
        self.assertEqual(prune_deferred_difficulty_rows('censorly'), 1)
        self.assertFalse(DailyGameDifficulty.objects.filter(placement=parked).exists())

    def test_only_the_first_scheduled_edition_is_a_debut(self):
        from games.daily.difficulty.core import is_debut_edition

        game = self.random_placement.game
        first = GameTaskGroup.objects.create(
            game=game, task_group=TaskGroup.objects.create(label='censorly-first'),
            number='1', name='1',
        )
        second = GameTaskGroup.objects.create(
            game=game, task_group=TaskGroup.objects.create(label='censorly-second'),
            number='2', name='2',
        )
        self.assertTrue(is_debut_edition(first))
        self.assertFalse(is_debut_edition(second))

    def test_censorly_rating_uses_word_attempts_as_a_component(self):
        metrics = _metrics(median_attempts=10, median_errors=4)
        norm = _norm(median_attempts=5, median_errors=2)

        rating = rate_difficulty_metrics('censorly', metrics, norm)

        self.assertEqual(rating['ratios']['attempts'], 2)
        # Twice the usual attempts sits on the upper bound, between 4 and 5.
        self.assertEqual(rating['scores']['attempts'], 4.5)
        self.assertEqual(rating['weights']['attempts'], 0.30)


class DifficultyHistoricalNormTests(TestCase):
    def _placement(self, game, number):
        group = TaskGroup.objects.create(label='{}-{}'.format(game.pk, number))
        return GameTaskGroup.objects.create(
            game=game, task_group=group, number=str(number), name=str(number),
        )

    def test_norm_does_not_mix_game_types(self):
        # Use production ids in snapshots because the service intentionally keys
        # the norm by exact daily game id.
        sections, _ = Project.objects.get_or_create(id='sections')
        for name in (
            'Правила Десяточки',
            'Правила турнирного режима',
            'Правила тренировочного режима',
        ):
            HTMLPage.objects.get_or_create(name=name)
        ladder, _ = Game.objects.get_or_create(
            id='ladder', defaults={'name': 'Ladder', 'author': 'test', 'project': sections},
        )
        alphabetty, _ = Game.objects.get_or_create(
            id='alphabetty', defaults={'name': 'Alphabetty', 'author': 'test', 'project': sections},
        )
        current = self._placement(ladder, 9901)
        ladder_history = self._placement(ladder, 9902)
        alphabet_history = self._placement(alphabetty, 9901)
        _write_snapshot(
            ladder_history,
            n=30,
            payload={'metrics': {'median_time': 100}},
        )
        _write_snapshot(
            alphabet_history,
            n=30,
            payload={'metrics': {'median_time': 1000}},
        )

        norm = historical_norm(current, _metrics(median_time=500))

        self.assertEqual(norm['median_time'], 100)

    def test_cached_norm_is_not_rescanned_on_each_rating(self):
        ladder, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Ladder',
                'author': 'test',
                'project': Project.objects.get_or_create(id='sections')[0],
            },
        )
        current = self._placement(ladder, 9910)
        history = self._placement(ladder, 9911)
        _write_snapshot(history, n=30, payload={'metrics': {'median_time': 42}})
        refresh_historical_norm('ladder')
        with patch('games.daily.difficulty.core._norm_values_from_snapshots') as scan:
            norm = historical_norm(current, _metrics(median_time=10))
        scan.assert_not_called()
        self.assertEqual(norm['median_time'], 42)


    def test_norm_refresh_reranks_stored_stars(self):
        ladder, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Ladder',
                'author': 'test',
                'project': Project.objects.get_or_create(id='sections')[0],
            },
        )
        # The debut stays out of the cutoffs, so it must not be one of the 20.
        self._placement(ladder, 9919)
        snapshots = []
        for index in range(20):
            rating = 2.0 + index * 0.1
            snapshots.append(_write_snapshot(
                self._placement(ladder, 9920 + index),
                n=40,
                stars=stars_for_rating(rating, None),
                payload={'metrics': {'median_time': 60}, 'adjusted_rating': rating,
                         'is_visible': True, 'stars': stars_for_rating(rating, None)},
            ))
        self.assertEqual(snapshots[-1].stars, 4)

        norm = refresh_historical_norm('ladder')

        self.assertEqual(len(norm.payload['star_cutoffs']), 4)
        hardest, easiest = (DailyGameDifficulty.objects.get(pk=row.pk) for row in (snapshots[-1], snapshots[0]))
        self.assertEqual((hardest.stars, hardest.payload['stars']), (5, 5))
        self.assertEqual(easiest.stars, 1)

    def test_debut_is_rated_but_stays_out_of_norm_and_cutoffs(self):
        from games.daily.difficulty.core import _actor_histories

        ladder, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Ladder',
                'author': 'test',
                'project': Project.objects.get_or_create(id='sections')[0],
            },
        )
        debut = self._placement(ladder, 9800)
        later = self._placement(ladder, 9801)
        current = self._placement(ladder, 9802)
        _write_snapshot(debut, n=40, stars=5, payload={
            'metrics': {'median_time': 1000}, 'adjusted_rating': 5.0, 'is_visible': True, 'stars': 5,
        })
        _write_snapshot(later, n=40, stars=3, payload={
            'metrics': {'median_time': 100}, 'adjusted_rating': 3.0, 'is_visible': True, 'stars': 3,
        })

        norm = refresh_historical_norm('ladder')

        self.assertEqual(norm.typical_time, 100)
        # The debut keeps its own stars.
        self.assertEqual(DailyGameDifficulty.objects.get(placement=debut).stars, 5)

        published = timezone.now()
        for index, placement in enumerate((debut, later)):
            DailyDifficultyActorResult.objects.create(
                placement=placement, game_id='ladder', actor='user:1', completed=True,
                published_at=published - timedelta(days=2 - index), time_seconds=60,
            )
        histories = _actor_histories(
            current, {'user:1'}, published_at=published, debut_pk=debut.pk,
        )
        self.assertEqual(len(histories['user:1']), 1)

        result = calculate_game_difficulty(debut, metrics=_metrics(n=40), actor_rows=[])
        self.assertTrue(result['is_debut'])
        self.assertTrue(result['is_visible'])

    def test_rerank_skips_snapshot_rewritten_after_read(self):
        ladder, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Ladder',
                'author': 'test',
                'project': Project.objects.get_or_create(id='sections')[0],
            },
        )
        stale_time = timezone.now() - timedelta(minutes=5)
        snapshot = _write_snapshot(
            self._placement(ladder, 9950), n=40, stars=3, calculated_at=stale_time,
            payload={'adjusted_rating': 4.9, 'is_visible': True, 'stars': 3},
        )
        rows = DailyGameDifficulty.objects.filter(pk=snapshot.pk).only('stars', 'payload', 'calculated_at')
        fresh = {'adjusted_rating': 1.1, 'is_visible': True, 'stars': 1, 'fresh': True}

        def worker_writes_meanwhile():
            stale = list(rows)
            DailyGameDifficulty.objects.filter(pk=snapshot.pk).update(
                stars=1, payload=fresh, calculated_at=timezone.now(),
            )
            return iter(stale)

        with patch.object(type(rows), 'iterator', lambda _self: worker_writes_meanwhile()):
            changed = restar_game_snapshots('ladder', [1.0, 2.0, 3.0, 4.0])

        snapshot.refresh_from_db()
        self.assertEqual(changed, 0)
        self.assertEqual((snapshot.stars, snapshot.payload), (1, fresh))


def _rating_result(placement, **overrides):
    result = {
        'game_id': placement.game_id,
        'placement_id': placement.pk,
        'number': placement.number,
        'n': 20,
        'stars': 3,
        'is_visible': True,
        'is_preliminary': False,
        'metrics': _metrics(n=20),
        'typical': _norm(),
        'norm_version': 1,
    }
    result.update(overrides)
    return result


class DifficultySchedulerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.project, _ = Project.objects.get_or_create(id='difficulty-tests')
        cls.checker, _ = CheckerType.objects.get_or_create(id='raddle')
        cls.game, _ = Game.objects.get_or_create(
            id='ladder',
            defaults={
                'name': 'Difficulty ladder',
                'author': 'test',
                'project': cls.project,
                'is_tournament': False,
                'requires_ticket': False,
            },
        )

    def _placement(self, number):
        group = TaskGroup.objects.create(label='sched-{}'.format(number))
        placement = GameTaskGroup.objects.create(
            game=self.game,
            task_group=group,
            number=str(number),
            name='Sched {}'.format(number),
        )
        with patch('games.realtime.track_compat.track_task_change'):
            Task.objects.create(
                task_group=group,
                number='1',
                task_type='raddle',
                checker=self.checker,
                checker_data=json.dumps({
                    'lengths': [3, 3, 3],
                    'hints': ['a', 'b'],
                    'words': ['AAA', 'BBB', 'CCC'],
                }),
            )
        return placement

    def _due_snapshot(self, placement, *, now, revision=1, published_at=None, **extra):
        published_at = published_at or (now - timedelta(hours=1))
        defaults = {
            'dirty': True,
            'data_revision': revision,
            'calculated_revision': 0,
            'refresh_not_before': now,
            'published_at': published_at,
            'refresh_claim_token': None,
            'refresh_claimed_until': None,
            'refresh_fail_count': 0,
        }
        defaults.update(extra)
        return _write_snapshot(placement, **defaults)

    def test_new_published_game_is_eligible_and_snapshot_clears_due(self):
        now = timezone.now()
        placement = self._placement(8801)
        snapshot = self._due_snapshot(placement, now=now)
        self.assertTrue(is_difficulty_refresh_due(placement, snapshot, now=now))

        visible = _rating_result(placement)
        with patch('games.daily.difficulty.refresh.calculate_game_difficulty', return_value=visible):
            results = refresh_due_daily_difficulties(now=now, limit=10, game_ids=('ladder',))
        self.assertEqual(len(results), 1)
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertFalse(snapshot.dirty)
        self.assertEqual(snapshot.calculated_revision, 1)
        self.assertGreater(snapshot.refresh_not_before, now)
        self.assertFalse(is_difficulty_refresh_due(placement, snapshot, now=now))

    def test_minute_tick_covers_every_game_but_one_censorly_edition(self):
        now = timezone.now()
        censorly, _ = Game.objects.get_or_create(
            id='censorly',
            defaults={
                'name': 'Censorly', 'author': 'test', 'project': self.project,
                'is_tournament': False, 'requires_ticket': False,
            },
        )
        for index in range(2):
            self._due_snapshot(self._placement(8850 + index), now=now)
            self._due_snapshot(
                GameTaskGroup.objects.create(
                    game=censorly,
                    task_group=TaskGroup.objects.create(label='minute censorly {}'.format(index)),
                    number=str(8860 + index),
                    name='Minute censorly {}'.format(index),
                ),
                now=now,
            )

        with patch(
            'games.daily.difficulty.refresh.calculate_game_difficulty',
            side_effect=lambda placement, **kwargs: _rating_result(placement),
        ):
            results = run_minute_difficulty_refresh(now=now)

        self.assertEqual(sorted(row['game_id'] for row in results), ['censorly', 'ladder', 'ladder'])
        self.assertEqual(DailyDifficultyQueueStatus.objects.get(pk=1).last_refreshed_count, 3)

    def test_first_run_deadline_follows_changed_publication_schedule(self):
        now = timezone.now()
        placement = self._placement(8813)
        old_publish_at = now + timedelta(days=18)
        new_publish_at = now - timedelta(hours=1)
        DailyGameDifficulty.objects.filter(placement=placement).update(
            calculated_at=None,
            published_at=old_publish_at,
            refresh_not_before=old_publish_at,
        )

        with patch(
            'games.daily.difficulty.core.published_at_for_placement',
            return_value=new_publish_at,
        ):
            ensure_daily_difficulty_row(placement, now=now)

        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.published_at, new_publish_at)
        self.assertEqual(snapshot.refresh_not_before, new_publish_at)
        self.assertTrue(is_difficulty_refresh_due(placement, snapshot, now=now))

    def test_changed_schedule_keeps_throttle_after_first_calculation(self):
        now = timezone.now()
        placement = self._placement(8814)
        old_deadline = now + timedelta(minutes=15)
        DailyGameDifficulty.objects.filter(placement=placement).update(
            calculated_at=now,
            published_at=now - timedelta(hours=1),
            refresh_not_before=old_deadline,
        )

        with patch(
            'games.daily.difficulty.core.published_at_for_placement',
            return_value=now - timedelta(hours=2),
        ):
            ensure_daily_difficulty_row(placement, now=now)

        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.published_at, now - timedelta(hours=2))
        self.assertEqual(snapshot.refresh_not_before, old_deadline)

    def test_minute_worker_repairs_recent_first_run_schedule(self):
        now = timezone.now()
        placement = self._placement(8816)
        published_at = now - timedelta(hours=1)
        DailyGameDifficulty.objects.filter(placement=placement).update(
            calculated_at=None,
            published_at=now + timedelta(days=18),
            refresh_not_before=now + timedelta(days=18),
        )

        with patch(
            'games.daily.page.section.current_number_for', return_value=8816,
        ), patch(
            'games.daily.difficulty.core.published_at_for_placement', return_value=published_at,
        ):
            created = ensure_recent_difficulty_rows(now=now, game_ids=('ladder',))

        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(created, 0)
        self.assertEqual(snapshot.refresh_not_before, published_at)
        self.assertTrue(is_difficulty_refresh_due(placement, snapshot, now=now))

    def test_saving_changed_publish_start_synchronizes_whole_queue(self):
        game, _ = Game.objects.get_or_create(
            id='salad',
            defaults={
                'name': 'Schedule sync salad',
                'author': 'test',
                'project': self.project,
                'is_tournament': False,
                'requires_ticket': False,
            },
        )
        game.tags = {'word_salad_publish_start': '2099-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        first_group = TaskGroup.objects.create(label='schedule-sync-first')
        second_group = TaskGroup.objects.create(label='schedule-sync-second')
        first = GameTaskGroup.objects.create(
            game=game, task_group=first_group, number='1', name='First',
        )
        second = GameTaskGroup.objects.create(
            game=game, task_group=second_group, number='2', name='Second',
        )
        preserved_throttle = timezone.now() + timedelta(minutes=15)
        DailyGameDifficulty.objects.filter(placement=second).update(
            calculated_at=timezone.now(),
            refresh_not_before=preserved_throttle,
        )

        game.tags = {'word_salad_publish_start': '2020-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])

        first_snapshot = DailyGameDifficulty.objects.get(placement=first)
        second_snapshot = DailyGameDifficulty.objects.get(placement=second)
        self.assertEqual(
            first_snapshot.published_at.astimezone(MOSCOW).date().isoformat(),
            '2020-01-01',
        )
        self.assertEqual(
            first_snapshot.refresh_not_before,
            first_snapshot.published_at,
        )
        self.assertEqual(
            second_snapshot.published_at.astimezone(MOSCOW).date().isoformat(),
            '2020-01-02',
        )
        self.assertEqual(second_snapshot.refresh_not_before, preserved_throttle)

    def test_saving_unrelated_game_tag_does_not_resync_schedule(self):
        game, _ = Game.objects.get_or_create(
            id='salad',
            defaults={
                'name': 'Unrelated tag salad',
                'author': 'test',
                'project': self.project,
                'is_tournament': False,
                'requires_ticket': False,
            },
        )
        game.tags = {'word_salad_publish_start': '2020-01-01T00:00:00+03:00'}
        game.save(update_fields=['tags'])
        game.tags = {
            **game.tags,
            'unrelated': 'value',
        }

        with patch('games.daily.difficulty.core.sync_daily_difficulty_schedule') as sync:
            game.save(update_fields=['tags'])

        sync.assert_not_called()

    def test_worker_writes_queue_heartbeat(self):
        now = timezone.now()
        with patch(
            'games.daily.difficulty.refresh.refresh_due_daily_difficulties',
            return_value=[{'game_id': 'ladder', 'number': '54'}],
        ):
            results = run_daily_difficulty_refresh(now=now, limit=7, worker='test')

        self.assertEqual(len(results), 1)
        status = DailyDifficultyQueueStatus.objects.get(pk=1)
        self.assertEqual(status.last_started_at, now)
        self.assertIsNotNone(status.last_success_at)
        self.assertEqual(status.last_refreshed_count, 1)
        self.assertEqual(status.last_limit, 7)
        self.assertTrue(status.last_worker.startswith('test:'))

    def test_queue_repair_reschedules_missed_first_run(self):
        now = timezone.now()
        placement = self._placement(8815)
        published_at = now - timedelta(hours=1)
        DailyGameDifficulty.objects.filter(placement=placement).update(
            calculated_at=None,
            published_at=published_at,
            refresh_not_before=None,
        )

        with patch(
            'games.daily.difficulty.core.published_at_for_placement',
            return_value=published_at,
        ):
            report = repair_daily_difficulty_queue(now=now)

        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(report['rescheduled'], 1)
        self.assertEqual(snapshot.refresh_not_before, published_at)
        self.assertTrue(is_difficulty_refresh_due(placement, snapshot, now=now))

    def test_admin_queue_dashboard_is_available(self):
        admin_user = User.objects.create_superuser(
            'difficulty-admin', 'difficulty-admin@example.com', 'secret',
        )
        self.client.force_login(admin_user)

        response = self.client.get(reverse('admin:games_dailygamedifficulty_queue'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Очередь подсчёта сложности')
        self.assertContains(response, 'Восстановить метаданные очереди')

    def test_new_attempt_bumps_revision_but_waits_for_throttle(self):
        now = timezone.now()
        placement = self._placement(8802)
        snapshot = self._due_snapshot(placement, now=now)
        visible = _rating_result(placement)
        with patch('games.daily.difficulty.refresh.calculate_game_difficulty', return_value=visible):
            refresh_due_daily_difficulties(now=now, limit=10, game_ids=('ladder',))

        mark_game_difficulty_changed(placement_id=placement.pk)
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.data_revision, 2)
        self.assertTrue(snapshot.dirty)
        self.assertFalse(is_difficulty_refresh_due(placement, snapshot, now=now))

        later = snapshot.refresh_not_before
        self.assertTrue(is_difficulty_refresh_due(placement, snapshot, now=later))
        with patch('games.daily.difficulty.refresh.calculate_game_difficulty', return_value=visible) as calc:
            results = refresh_due_daily_difficulties(now=later, limit=10, game_ids=('ladder',))
        calc.assert_called()
        self.assertEqual(results[0]['placement_id'], placement.pk)
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.calculated_revision, 2)
        self.assertFalse(snapshot.dirty)

    def test_repeated_dirty_marks_coalesce_until_refresh_claims_row(self):
        now = timezone.now()
        placement = self._placement(8820)
        snapshot = self._due_snapshot(
            placement,
            now=now,
            revision=4,
            dirty=True,
            refresh_not_before=now + timedelta(minutes=5),
        )

        mark_game_difficulty_changed(placement_id=placement.pk)
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.data_revision, 4)

        snapshot.refresh_claim_token = uuid.uuid4()
        snapshot.save(update_fields=['refresh_claim_token'])
        mark_game_difficulty_changed(placement_id=placement.pk)
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.data_revision, 5)
        self.assertTrue(snapshot.dirty)

    def test_two_workers_claim_distinct_due_rows(self):
        now = timezone.now()
        first = self._placement(8803)
        second = self._placement(8804)
        self._due_snapshot(first, now=now, published_at=now - timedelta(hours=1))
        self._due_snapshot(second, now=now, published_at=now - timedelta(hours=2))

        claimed_a = claim_due_daily_difficulties(now=now, limit=1, game_ids=('ladder',))
        claimed_b = claim_due_daily_difficulties(now=now, limit=1, game_ids=('ladder',))
        self.assertEqual(len(claimed_a), 1)
        self.assertEqual(len(claimed_b), 1)
        self.assertNotEqual(claimed_a[0].snapshot_id, claimed_b[0].snapshot_id)
        claimed_ids = {claimed_a[0].placement.pk, claimed_b[0].placement.pk}
        self.assertEqual(claimed_ids, {first.pk, second.pk})

        claimed_c = claim_due_daily_difficulties(now=now, limit=10, game_ids=('ladder',))
        self.assertEqual(claimed_c, [])

    def test_revision_race_during_calculation_keeps_row_dirty(self):
        now = timezone.now()
        placement = self._placement(8805)
        self._due_snapshot(placement, now=now, revision=10)
        claimed = claim_due_daily_difficulties(now=now, limit=1, game_ids=('ladder',))
        self.assertEqual(claimed[0].claimed_revision, 10)

        mark_game_difficulty_changed(placement_id=placement.pk)
        written = persist_difficulty_snapshot(
            placement,
            _rating_result(placement),
            now=now,
            claimed_revision=10,
            claim_token=claimed[0].token,
        )
        self.assertEqual(written, 1)
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.calculated_revision, 10)
        self.assertEqual(snapshot.data_revision, 11)
        self.assertTrue(snapshot.dirty)
        self.assertTrue(is_difficulty_refresh_due(
            placement, snapshot, now=snapshot.refresh_not_before,
        ))

    def test_active_lease_blocks_other_worker_until_expiry(self):
        now = timezone.now()
        placement = self._placement(8806)
        self._due_snapshot(placement, now=now)
        claimed = claim_due_daily_difficulties(now=now, limit=1, game_ids=('ladder',))
        self.assertEqual(len(claimed), 1)
        self.assertEqual(
            claim_due_daily_difficulties(now=now + timedelta(minutes=1), limit=1, game_ids=('ladder',)),
            [],
        )
        later = now + timedelta(minutes=6)
        reclaimed = claim_due_daily_difficulties(now=later, limit=1, game_ids=('ladder',))
        self.assertEqual(len(reclaimed), 1)
        self.assertEqual(reclaimed[0].placement.pk, placement.pk)
        self.assertNotEqual(reclaimed[0].token, claimed[0].token)

    def test_stale_worker_cannot_overwrite_newer_claim(self):
        now = timezone.now()
        placement = self._placement(8807)
        self._due_snapshot(placement, now=now, revision=1)
        worker_a = claim_due_daily_difficulties(now=now, limit=1, game_ids=('ladder',))[0]

        later = now + timedelta(minutes=6)
        worker_b = claim_due_daily_difficulties(now=later, limit=1, game_ids=('ladder',))[0]
        b_result = _rating_result(placement, stars=5, n=40)
        self.assertEqual(
            persist_difficulty_snapshot(
                placement,
                b_result,
                now=later,
                claimed_revision=worker_b.claimed_revision,
                claim_token=worker_b.token,
            ),
            1,
        )
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.stars, 5)
        self.assertEqual(snapshot.n, 40)

        a_result = _rating_result(placement, stars=1, n=6)
        self.assertEqual(
            persist_difficulty_snapshot(
                placement,
                a_result,
                now=later + timedelta(minutes=1),
                claimed_revision=worker_a.claimed_revision,
                claim_token=worker_a.token,
            ),
            0,
        )
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.stars, 5)
        self.assertEqual(snapshot.n, 40)

    def test_calculation_error_keeps_dirty_and_applies_backoff(self):
        now = timezone.now()
        placement = self._placement(8808)
        self._due_snapshot(placement, now=now, revision=4)
        claimed = claim_due_daily_difficulties(now=now, limit=1, game_ids=('ladder',))[0]
        with patch('games.daily.difficulty.refresh.logger'), patch(
            'games.daily.difficulty.refresh.calculate_game_difficulty',
            side_effect=RuntimeError('boom'),
        ):
            self.assertIsNone(refresh_claimed_difficulty(claimed, now=now))
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertTrue(snapshot.dirty)
        self.assertEqual(snapshot.calculated_revision, 0)
        self.assertEqual(snapshot.data_revision, 4)
        self.assertEqual(snapshot.refresh_fail_count, 1)
        self.assertEqual(snapshot.refresh_not_before, now + retry_delay_for_fail_count(1))
        self.assertIn('boom', snapshot.refresh_last_error)
        self.assertIsNone(snapshot.refresh_claim_token)

        later = snapshot.refresh_not_before
        claimed_again = claim_due_daily_difficulties(now=later, limit=1, game_ids=('ladder',))[0]
        visible = _rating_result(placement)
        with patch('games.daily.difficulty.refresh.calculate_game_difficulty', return_value=visible):
            self.assertIsNotNone(refresh_claimed_difficulty(claimed_again, now=later))
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertEqual(snapshot.refresh_fail_count, 0)
        self.assertEqual(snapshot.refresh_last_error, '')
        self.assertFalse(snapshot.dirty)

    def test_retry_backoff_grows_then_caps(self):
        self.assertEqual(retry_delay_for_fail_count(1), timedelta(minutes=5))
        self.assertEqual(retry_delay_for_fail_count(2), timedelta(minutes=15))
        self.assertEqual(retry_delay_for_fail_count(3), timedelta(hours=1))
        self.assertEqual(retry_delay_for_fail_count(4), timedelta(hours=6))
        self.assertEqual(retry_delay_for_fail_count(9), timedelta(hours=6))

    def test_scheduler_skips_clean_and_old_unplayed_games(self):
        now = timezone.now()
        clean = self._placement(8809)
        old = self._placement(8810)
        _write_snapshot(
            clean,
            dirty=False,
            data_revision=1,
            calculated_revision=1,
            refresh_not_before=now - timedelta(days=1),
            published_at=now - timedelta(days=40),
        )
        _write_snapshot(
            old,
            dirty=False,
            data_revision=3,
            calculated_revision=3,
            refresh_not_before=now - timedelta(days=8),
            published_at=now - timedelta(days=40),
        )
        with patch('games.daily.difficulty.refresh.calculate_game_difficulty') as calc:
            results = refresh_due_daily_difficulties(now=now, limit=10, game_ids=('ladder',))
        calc.assert_not_called()
        self.assertEqual(results, [])

        mark_game_difficulty_changed(placement_id=old.pk)
        snapshot = DailyGameDifficulty.objects.get(placement=old)
        self.assertTrue(snapshot.dirty)
        self.assertTrue(is_difficulty_refresh_due(placement=old, snapshot=snapshot, now=now))
        visible = _rating_result(old)
        with patch('games.daily.difficulty.refresh.calculate_game_difficulty', return_value=visible) as calc:
            results = refresh_due_daily_difficulties(now=now, limit=10, game_ids=('ladder',))
        calc.assert_called()
        self.assertEqual(results[0]['placement_id'], old.pk)

    def test_page_open_does_not_calculate(self):
        placement = self._placement(8811)
        DailyGameDifficulty.objects.filter(placement=placement).delete()
        with patch('games.daily.difficulty.core.calculate_game_difficulty') as calc:
            self.assertIsNone(get_game_difficulty(placement))
            self.assertEqual(get_cached_game_difficulties([placement]), {})
        calc.assert_not_called()

    def test_stale_claim_token_object_still_rejected(self):
        now = timezone.now()
        placement = self._placement(8812)
        snapshot = self._due_snapshot(placement, now=now)
        stale = ClaimedDifficultyRefresh(
            snapshot_id=snapshot.pk,
            placement=placement,
            token=uuid.uuid4(),
            claimed_revision=1,
        )
        self.assertEqual(
            persist_difficulty_snapshot(
                placement,
                _rating_result(placement),
                now=now,
                claimed_revision=1,
                claim_token=stale.token,
            ),
            0,
        )
        snapshot = DailyGameDifficulty.objects.get(placement=placement)
        self.assertTrue(snapshot.dirty)
        self.assertEqual(snapshot.calculated_revision, 0)


class CrypticDifficultyObservationTests(TestCase):
    """Криптики: wrong answers are errors, hints are help, «Сдаться» is not a solve."""

    GAME_ID = 'cryptic'

    def setUp(self):
        from games.models import Hint

        project, _ = Project.objects.get_or_create(id='sections')
        CheckerType.objects.get_or_create(id='equals_with_possible_spaces')
        self.game, _ = Game.objects.update_or_create(
            id=self.GAME_ID, defaults={'name': self.GAME_ID, 'author': 'test', 'project': project, 'is_tournament': False},
        )
        group = TaskGroup.objects.create(label='Криптик 1')
        self.placement = GameTaskGroup.objects.create(game=self.game, task_group=group, number='1', name='Криптик 1')
        with patch('games.realtime.track_compat.track_task_change'):
            self.task = Task.objects.create(
                task_group=group, number='1', checker_id='equals_with_possible_spaces',
                checker_data='ЖЕМЧУЖИНА', answer='ЖЕМЧУЖИНА', points=4,
            )
        self.hint = Hint.objects.create(task=self.task, number='1', desc='раскрыть теги', points_penalty=1)
        self.give_up = Hint.objects.create(task=self.task, number='999', desc='give_up', points_penalty=3)

    def _attempt(self, anon_key, when, status):
        attempt = Attempt.manager.create(
            anon_key=anon_key, task=self.task, game=self.game,
            task_revision=self.task.attempt_revision, text='x', status=status, points=0,
        )
        Attempt.manager.filter(pk=attempt.pk).update(time=when)

    def _hint(self, anon_key, hint):
        from games.models import HintAttempt

        HintAttempt.objects.create(anon_key=anon_key, hint=hint, is_real_request=True)

    def test_hints_errors_and_give_up(self):
        from games.daily.difficulty.core import SUPPORTED_GAME_IDS

        self.assertIn(self.GAME_ID, SUPPORTED_GAME_IDS)
        base = timezone.now() - timedelta(hours=2)
        self._attempt('clean', base, 'Ok')
        self._attempt('hinted', base, 'Wrong')
        self._hint('hinted', self.hint)
        self._attempt('hinted', base + timedelta(seconds=40), 'Ok')
        self._attempt('quitter', base, 'Wrong')
        self._hint('quitter', self.hint)
        self._hint('quitter', self.give_up)
        self._attempt('quitter', base + timedelta(seconds=90), 'Ok')

        rows = {row['actor']: row for row in observe_actor_results(self.placement, now=timezone.now())}

        self.assertEqual(set(rows), {'anon:clean', 'anon:hinted', 'anon:quitter'})
        self.assertEqual((rows['anon:clean']['completed'], rows['anon:clean']['used_help']), (True, False))
        self.assertEqual((rows['anon:hinted']['completed'], rows['anon:hinted']['used_help'], rows['anon:hinted']['errors']), (True, True, 1))
        self.assertFalse(rows['anon:quitter']['completed'])
        self.assertTrue(rows['anon:quitter']['abandoned'])
        self.assertTrue(rows['anon:quitter']['unfinished'])

    def test_time_comes_from_the_page_timer(self):
        from games.models import DailySolveTiming

        base = timezone.now() - timedelta(hours=2)
        for anon_key in ('timed', 'untimed', 'playing'):
            self._attempt(anon_key, base, 'Wrong' if anon_key == 'playing' else 'Ok')
        common = {'game': self.game, 'task_group': self.placement.task_group}
        DailySolveTiming.objects.create(
            anon_key='timed', status='completed', accumulated_ms=95000, frozen_ms=90000, **common,
        )
        DailySolveTiming.objects.create(anon_key='playing', accumulated_ms=30000, **common)
        DailySolveTiming.objects.create(
            anon_key='opened-only', status='completed', frozen_ms=5000, **common,
        )

        rows = {row['actor']: row for row in observe_actor_results(self.placement, now=timezone.now())}

        self.assertEqual(set(rows), {'anon:timed', 'anon:untimed', 'anon:playing'})
        # Solved with the first attempt: the gap between attempts would be 0.
        self.assertEqual(rows['anon:timed']['time_seconds'], 90.0)
        self.assertIsNone(rows['anon:untimed']['time_seconds'])
        self.assertEqual(rows['anon:playing']['time_seconds'], 30.0)


class AdventDifficultyTests(CrypticDifficultyObservationTests):
    """New Year Hunt is rated like a cryptic, against its own norm, in English on its English pages."""

    GAME_ID = 'advent'

    def test_weighted_like_a_cryptic(self):
        rating = rate_difficulty_metrics('advent', _metrics(), _norm())
        self.assertEqual(rating['weights'], rate_difficulty_metrics('cryptic', _metrics(), _norm())['weights'])

    def test_badge_follows_the_page_language(self):
        from games.daily.difficulty.core import _public_context
        from games.site.ui_copy import LANG_EN, reset_ui_page_lang, set_ui_page_lang

        result = {'is_visible': True, 'stars': 4, 'is_preliminary': False}
        self.assertEqual(_public_context(result)['tooltip'], 'Сложность: Сложная')
        token = set_ui_page_lang(LANG_EN)
        try:
            badge = _public_context(result)
            preliminary = _public_context({**result, 'is_preliminary': True})
        finally:
            reset_ui_page_lang(token)
        self.assertEqual(badge['tooltip'], 'Difficulty: Hard')
        self.assertEqual(badge['aria_label'], 'Difficulty: 4 of 5, hard.')
        self.assertIsNone(preliminary['tooltip'])
        self.assertEqual(preliminary['aria_label'], 'Difficulty: 4 of 5, hard. Preliminary rating.')
