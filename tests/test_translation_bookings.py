from unittest import TestCase

from civic_talks.contracts import AttendanceNeed, CourseSlotReader, Rejected
from civic_talks.translation_bookings import (
    READY,
    REJECTED,
    build_translation_slate,
    serialize_slate,
)
from civic_talks.translation_bookings.allocation import (
    allocate,
    available_seats,
    evaluate_session,
    is_hot_session,
)
from civic_talks.translation_bookings.contracts import TranslationNeed, TranslationPolicy

NOW = 1_000_000
HOUR = 3600
ACTOR = CourseSlotReader('scheduler', ('public',))


def need(directed=0, walkup=0, area='river', at=NOW, administrator=False):
    actor = CourseSlotReader('scheduler', ('public',), administrator)
    body = {
        'query': 'renter workshop',
        'at': at,
        'options': {
            'neighborhood': area,
            'translation_booking': {
                'directed_requests': directed,
                'walkup_requests': walkup,
            },
        },
    }
    return AttendanceNeed.from_body(body, actor)


def session(**changes):
    record = {
        'id': 'river-intro',
        '_revision': 1,
        'lecture_title': 'Tenant Workshop · 河畔租住基础课',
        'area': 'river',
        'booking_state': 'open',
        'course_slot_live_from': NOW - HOUR,
        'course_slot_live_until': NOW + 6 * HOUR,
        'starts_at': NOW + 3 * HOUR,
        'seats': 30,
        'expected_turnout': 20.0,
        'translation_capacity': 10.0,
        'translation_reserved': 4.0,
        'plan_attendance_updated_at': NOW - 600,
        'plan_attendance_batch': 'readings-1',
        'course_slot_restrictions': [],
        'course_slot_holds': [],
    }
    record.update(changes)
    return record


class Edition:
    def __init__(self, records, rules=None, revision=1):
        self.course_slot_records = tuple(records)
        self.talk_edition_id = revision
        self.talk_rules = rules or {}


class TestSessionEligibility(TestCase):

    def verdict(self, record, directed=0, walkup=0, **need_kwargs):
        return evaluate_session(record, TranslationNeed.from_options(need(directed, walkup, **need_kwargs)))

    def test_healthy_session_is_placeable(self):
        self.assertIsNone(self.verdict(session()).code)

    def test_session_that_already_started_is_refused(self):
        verdict = self.verdict(session(starts_at=NOW - 1))
        self.assertEqual(verdict.code, 'session-already-started')
        boundary = self.verdict(session(starts_at=NOW))
        self.assertEqual(boundary.code, 'session-already-started')

    def test_session_inside_hold_window_is_refused(self):
        hold = {'code': 'close-for-review', 'from': NOW - 10, 'until': NOW + 10}
        verdict = self.verdict(session(course_slot_holds=[hold]))
        self.assertEqual(verdict.code, 'operator-hold')

    def test_hold_ending_at_query_moment_no_longer_applies(self):
        hold = {'code': 'close-for-review', 'from': NOW - 100, 'until': NOW}
        self.assertIsNone(self.verdict(session(course_slot_holds=[hold])).code)

    def test_suspended_and_administrative_hold_never_make_the_slate(self):
        self.assertEqual(self.verdict(session(course_slot_restrictions=['suspended'])).code, 'suspended-record')
        self.assertEqual(
            self.verdict(session(course_slot_restrictions=['administrative-hold'])).code,
            'administrative-hold',
        )

    def test_closed_and_other_area_sessions_are_masked(self):
        self.assertEqual(self.verdict(session(booking_state='withdrawn')).code, 'closed-record')
        self.assertEqual(self.verdict(session(area='central')).code, 'out-of-area')
        self.assertEqual(self.verdict(session(area='*')).code, None)

    def test_expected_turnout_over_room_capacity_refuses_arrangement(self):
        verdict = self.verdict(session(expected_turnout=31.0))
        self.assertEqual(verdict.code, 'expected-turnout-over-capacity')

    def test_zero_translation_capacity_is_refused(self):
        verdict = self.verdict(session(translation_capacity=0.0))
        self.assertEqual(verdict.code, 'insufficient-translation-capacity')

    def test_malformed_integer_is_masked_per_record(self):
        verdict = self.verdict(session(starts_at='soon'))
        self.assertTrue(verdict.code.startswith('malformed-'))


class TestAvailableSeats(TestCase):

    def test_remainder_uses_capacity_minus_reserved(self):
        available, considered, excluded = available_seats(session(), TranslationNeed.from_options(need()))
        self.assertEqual(available, 6)
        self.assertEqual(len(considered), 1)
        self.assertEqual(excluded, 0)

    def test_future_observation_is_excluded_from_available_seats(self):
        # TRAP-42: a late reading stamped after the query moment cannot count.
        record = session(plan_attendance_updated_at=NOW + 1)
        available, considered, excluded = available_seats(record, TranslationNeed.from_options(need()))
        self.assertEqual(available, 0)
        self.assertEqual(considered, ())
        self.assertEqual(excluded, 1)

    def test_future_segment_ignored_while_timely_segment_counts(self):
        record = session(segments=[
            {'plan_attendance_updated_at': NOW - 100, 'plan_attendance_batch': 'old',
             'translation_capacity': 8.0, 'translation_reserved': 2.0},
            {'plan_attendance_updated_at': NOW + 50, 'plan_attendance_batch': 'late',
             'translation_capacity': 8.0, 'translation_reserved': 0.0},
        ])
        available, considered, excluded = available_seats(record, TranslationNeed.from_options(need()))
        self.assertEqual(available, 6)
        self.assertEqual([entry['batch'] for entry in considered], ['old'])
        self.assertEqual(excluded, 1)

    def test_conservative_reading_uses_smallest_timely_remainder(self):
        record = session(segments=[
            {'plan_attendance_updated_at': NOW - 200, 'translation_capacity': 10.0, 'translation_reserved': 1.0},
            {'plan_attendance_updated_at': NOW - 100, 'translation_capacity': 10.0, 'translation_reserved': 7.0},
        ])
        available, _, _ = available_seats(record, TranslationNeed.from_options(need()))
        self.assertEqual(available, 3)

    def test_reserved_exceeding_capacity_is_rejected_not_clamped(self):
        record = session(translation_reserved=99.0)
        with self.assertRaises(Rejected):
            available_seats(record, TranslationNeed.from_options(need()))


class TestTwoRouteAllocation(TestCase):
    def setUp(self):
        self.policy = TranslationPolicy.from_rules({})

    def test_hot_session_reserves_two_seats_for_directed_route(self):
        hot = session(starts_at=NOW + 1800)  # within the default one-hour hot window
        self.assertTrue(is_hot_session(hot, TranslationNeed.from_options(need()), self.policy))
        result = allocate(hot, TranslationNeed.from_options(need(directed=3, walkup=5)),
                          self.policy, 3, 5)
        self.assertTrue(result.is_hot_session)
        self.assertEqual(result.directed_reserved, 2)
        self.assertEqual(result.directed_seats, 3)
        self.assertEqual(result.walkup_seats, 3)  # only what remains after directed
        self.assertLessEqual(result.directed_seats + result.walkup_seats,
                             result.available_translation_seats)

    def test_hot_protected_block_remains_empty_on_directed_no_show(self):
        # With no directed demand, the protected block cannot be handed to walk-up:
        # a no-show leaves those seats empty rather than stranding a walk-up resident.
        hot = session(starts_at=NOW + 600, translation_reserved=8.0)
        result = allocate(hot, TranslationNeed.from_options(need(directed=0, walkup=10)),
                          self.policy, 0, 10)
        self.assertEqual(result.directed_seats, 0)
        self.assertEqual(result.directed_reserved, 2)
        self.assertEqual(result.walkup_seats, 0)  # both free seats sit inside the protected block
        self.assertIn('walkup-demand-unmet', result.checks)

    def test_hot_block_serves_directed_first_and_keeps_extra_for_walkup(self):
        # Six free seats, two protected. One directed booking takes a protected seat;
        # walk-up can still use the four unprotected seats.
        hot = session(starts_at=NOW + 600, translation_reserved=4.0)
        result = allocate(hot, TranslationNeed.from_options(need(directed=1, walkup=10)),
                          self.policy, 1, 10)
        self.assertTrue(result.is_hot_session)
        self.assertEqual(result.directed_reserved, 2)
        self.assertEqual(result.directed_seats, 1)
        self.assertEqual(result.walkup_seats, 4)
        self.assertEqual(result.directed_seats + result.walkup_seats, 5)

    def test_non_hot_session_caps_walkup_route_by_share(self):
        cold = session(starts_at=NOW + 5 * HOUR)
        result = allocate(cold, TranslationNeed.from_options(need(directed=0, walkup=10)),
                          self.policy, 0, 10)
        self.assertFalse(result.is_hot_session)
        self.assertEqual(result.walkup_seats, 3)  # half of six available seats

    def test_routes_together_never_exceed_available_seats(self):
        cold = session(starts_at=NOW + 4 * HOUR, translation_reserved=0.0)
        result = allocate(cold, TranslationNeed.from_options(need(directed=8, walkup=8)),
                          self.policy, 8, 8)
        self.assertEqual(result.directed_seats + result.walkup_seats,
                         result.available_translation_seats)


class TestSlateService(TestCase):

    def build(self, records, directed=0, walkup=0, rules=None, **need_kwargs):
        edition = Edition(records, rules)
        return build_translation_slate(edition, need(directed, walkup, **need_kwargs))

    def test_ready_slate_lists_placeable_sessions_and_offers(self):
        slate = self.build([session()], directed=2, walkup=2)
        self.assertEqual(slate.state, READY)
        self.assertEqual(len(slate.items), 1)
        self.assertEqual(slate.directed_offered, 2)
        self.assertEqual(slate.walkup_offered, 2)
        payload = serialize_slate(slate)
        self.assertEqual(payload['translation_demand']['directed_requests'], 2)
        self.assertEqual(payload['items'][0]['opening_session'], 'river-intro')

    def test_capacity_failure_rejects_the_whole_arrangement_with_empty_items(self):
        over = session(id='over', expected_turnout=40.0)
        slate = self.build([session(), over], directed=2, walkup=2)
        self.assertEqual(slate.state, REJECTED)
        self.assertEqual(slate.items, ())
        self.assertIn('expected-turnout-over-capacity', slate.reasons)

    def test_started_and_held_sessions_never_appear_but_do_not_reject_others(self):
        started = session(id='started', starts_at=NOW - 10)
        hold = {'code': 'review', 'from': NOW - 5, 'until': NOW + 5}
        held = session(id='held', course_slot_holds=[hold])
        good = session(id='good')
        slate = self.build([started, held, good], directed=1, walkup=1)
        self.assertEqual(slate.state, READY)
        self.assertEqual([item.opening_session for item in slate.items], ['good'])
        self.assertEqual(slate.reasons.get('session-already-started'), 1)
        self.assertEqual(slate.reasons.get('operator-hold'), 1)

    def test_demand_spreads_across_sessions_in_start_time_order(self):
        first = session(id='first', starts_at=NOW + HOUR, translation_reserved=0.0)
        second = session(id='second', starts_at=NOW + 2 * HOUR, translation_reserved=0.0)
        slate = self.build([second, first], directed=15, walkup=0)
        self.assertEqual([item.opening_session for item in slate.items], ['first', 'second'])
        self.assertEqual(slate.directed_offered, 15)  # 10 from first session + 5 from second

    def test_unmet_demand_is_visible_in_reasons_and_totals(self):
        slate = self.build([session()], directed=100, walkup=100)
        self.assertEqual(slate.directed_offered + slate.walkup_offered, 6)
        self.assertLess(slate.directed_offered, 100)
        self.assertTrue(any('unmet' in check for item in slate.items for check in item.checks))

    def test_future_observation_means_no_current_seat_and_refuses(self):
        blind = session(plan_attendance_updated_at=NOW + 1)
        slate = self.build([blind], directed=1, walkup=0)
        self.assertEqual(slate.state, REJECTED)
        self.assertIn('insufficient-translation-capacity', slate.reasons)

    def test_all_blocking_sessions_yield_rejected_state_without_capacity_failure(self):
        held = {'code': 'review', 'from': NOW - 5, 'until': NOW + 5}
        slate = self.build([session(course_slot_holds=[held])], directed=1, walkup=0)
        self.assertEqual(slate.state, REJECTED)
        self.assertEqual(slate.items, ())

    def test_request_validation_rejects_unknown_booking_fields(self):
        actor = CourseSlotReader('scheduler', ('public',))
        body = {'query': 'x', 'at': NOW,
                'options': {'neighborhood': 'river',
                            'translation_booking': {'directed_requests': 1, 'bogus': 2}}}
        with self.assertRaises(Rejected) as failure:
            build_translation_slate(Edition([session()]), AttendanceNeed.from_body(body, actor))
        self.assertEqual(failure.exception.code, 'invalid-translation-booking')

    def test_hot_window_and_reserve_seats_are_published_rules(self):
        policy = TranslationPolicy.from_rules(
            {'translation_hot_window_seconds': 7200, 'translation_hot_reserved_seats': 3})
        self.assertEqual(policy.hot_session_window_seconds, 7200)
        self.assertEqual(policy.hot_reserved_seats, 3)

    def test_protected_hot_session_stays_on_slate_even_without_directed_demand(self):
        hot = session(id='hot', starts_at=NOW + 900, translation_capacity=2.0,
                      translation_reserved=0.0)
        slate = self.build([hot], directed=0, walkup=3)
        self.assertEqual(slate.state, READY)
        self.assertEqual(len(slate.items), 1)
        only = slate.items[0]
        self.assertTrue(only.is_hot_session)
        self.assertEqual(only.directed_reserved, 2)
        self.assertEqual(only.directed_seats, 0)
        self.assertEqual(only.walkup_seats, 0)
        self.assertIn('protected-block-awaiting-directed', only.checks)
        self.assertEqual(slate.walkup_offered, 0)

    def test_directed_demand_consumes_protected_block_before_walkup(self):
        hot = session(id='hot', starts_at=NOW + 900, translation_reserved=2.0)
        slate = self.build([hot], directed=2, walkup=4)
        only = slate.items[0]
        self.assertEqual(only.directed_seats, 2)
        self.assertEqual(only.walkup_seats, 4)  # six free seats minus two directed
        self.assertEqual(slate.directed_offered, 2)
        self.assertEqual(slate.walkup_offered, 4)

    def test_malformed_record_is_masked_as_blocking_not_a_server_fault(self):
        broken = session(id='broken', starts_at='not-a-time')
        good = session(id='good')
        slate = self.build([broken, good], directed=1, walkup=1)
        self.assertEqual(slate.state, READY)
        self.assertEqual([item.opening_session for item in slate.items], ['good'])
        self.assertTrue(any(code.startswith('malformed-') for code in slate.reasons))
