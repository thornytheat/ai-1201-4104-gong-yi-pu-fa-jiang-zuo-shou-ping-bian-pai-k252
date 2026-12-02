from ..contracts import Rejected, finite, integer
from .contracts import SessionVerdict, TranslationAllocation


def _stamp(record, key):
    return integer(record.get(key), key)


def session_timing(course_slot, need):
    """Reject sessions that already started or are inside an administrative hold."""
    state = course_slot.get('booking_state')
    if state != 'open':
        return 'closed-record' if state in ('closed', 'paused', 'withdrawn') else 'malformed-state'
    live_from = integer(course_slot.get('course_slot_live_from'), 'course_slot_live_from')
    live_until = integer(course_slot.get('course_slot_live_until'), 'course_slot_live_until')
    if live_from >= live_until:
        return 'invalid-effective-window'
    if not live_from <= need.talk_as_of < live_until:
        return 'outside-effective-window'
    if course_slot.get('area') != need.talk_area and course_slot.get('area') != '*':
        return 'out-of-area'
    restrictions = course_slot.get('course_slot_restrictions', [])
    if not isinstance(restrictions, list):
        raise Rejected('invalid-restrictions', 'course_slot_restrictions must be a list')
    flags = {entry for entry in restrictions if isinstance(entry, str)}
    if 'suspended' in flags:
        return 'suspended-record'
    if 'administrative-hold' in flags:
        return 'administrative-hold'
    if _active_hold(course_slot, need):
        return 'operator-hold'
    starts_at = integer(course_slot.get('starts_at'), 'starts_at')
    # A lecture that already began cannot be placed on a new handoff slate.
    if starts_at <= need.talk_as_of:
        return 'session-already-started'
    return None


def _active_hold(course_slot, need):
    holds = course_slot.get('course_slot_holds', [])
    if not isinstance(holds, list) or len(holds) > 64:
        raise Rejected('invalid-review-holds', 'review_holds must list time-bounded holds')
    for entry in holds:
        if not isinstance(entry, dict):
            raise Rejected('invalid-review-hold', 'review hold must be an object')
        start = integer(entry.get('from'), 'review hold start')
        until = integer(entry.get('until'), 'review hold end')
        if start >= until:
            raise Rejected('invalid-review-hold', 'invalid review hold interval')
        scope = entry.get('audience', 'all')
        if scope not in ('all', 'public', 'operators'):
            raise Rejected('invalid-review-hold', 'unrecognized review hold audience')
        applies = scope == 'all' or (scope == 'operators' and need.actor_administrator) \
            or (scope == 'public' and not need.actor_administrator)
        if applies and start <= need.talk_as_of < until:
            return True
    return False


def evaluate_session(course_slot, need):
    try:
        reason = session_timing(course_slot, need)
        if reason:
            return SessionVerdict(reason)
        capacity = translation_capacity(course_slot)
        if capacity <= 0:
            return SessionVerdict('insufficient-translation-capacity', ('translation_capacity',))
        available, considered, excluded = available_seats(course_slot, need)
        turnout = expected_turnout(course_slot)
        total_seats = integer(course_slot.get('seats'), 'seats', maximum=100_000)
        if turnout > total_seats:
            return SessionVerdict('expected-turnout-over-capacity', ('expected_turnout', 'seats'))
        if available <= 0:
            return SessionVerdict('insufficient-translation-capacity',
                                  ('translation_capacity', 'available_translation_seats'))
        return SessionVerdict(details=('translation-open',))
    except Rejected as error:
        return SessionVerdict('malformed-' + error.code.removeprefix('invalid-'))


def translation_capacity(course_slot):
    """Whole supported seats; a fractional interpreter capacity floors to a countable seat."""
    value = finite(course_slot.get('translation_capacity'), 'translation_capacity', 0.0, 40.0)
    return int(value // 1)


def expected_turnout(course_slot):
    return finite(course_slot.get('expected_turnout'), 'expected_turnout', 0.0, 200.0)


def _observation_records(course_slot):
    segments = course_slot.get('segments')
    if segments is None:
        return [course_slot]
    if not isinstance(segments, list):
        raise Rejected('invalid-segments', 'segments must be a list of observation records')
    return segments


def available_seats(course_slot, need):
    """Count remaining translation seats from timely observations only.

    A late observation stamped after the query moment is excluded: it cannot
    inflate (or shrink) the seats available at the decision time.
    """
    stamp_field = 'plan_attendance_updated_at'
    batch_field = 'plan_attendance_batch'
    considered = []
    excluded = 0
    readings = []
    for record in _observation_records(course_slot):
        if stamp_field not in record:
            excluded += 1
            continue
        observed_at = integer(record[stamp_field], stamp_field)
        if observed_at > need.talk_as_of:
            excluded += 1
            continue
        capacity = finite(record.get('translation_capacity'), 'translation_capacity', 0.0, 40.0)
        reserved = finite(record.get('translation_reserved', 0), 'translation_reserved', 0.0, 40.0)
        if reserved > capacity:
            raise Rejected('negative-translation-seats', 'reserved translation seats exceed capacity')
        remaining = int((capacity - reserved) // 1)
        readings.append(max(0, remaining))
        considered.append({
            'batch': str(record.get(batch_field, 'unbatched')),
            'as_of': observed_at,
            'remaining_translation_seats': max(0, remaining),
        })
    if not readings:
        return 0, tuple(considered), excluded
    # The conservative reading drives the handoff: the smallest timely remainder.
    return min(readings), tuple(considered), excluded


def is_hot_session(course_slot, need, policy):
    starts_at = integer(course_slot.get('starts_at'), 'starts_at')
    return 0 < starts_at - need.talk_as_of <= policy.hot_session_window_seconds


def allocate(course_slot, need, policy, remaining_directed, remaining_walkup):
    """Split the available translation seats across the two booking routes.

    Hot sessions protect a fixed block for the already-contacted residents
    (directed reservations). Walk-up signups can only use seats outside that
    block, so a protected seat stays empty on a directed no-show rather than
    being promised to a temporary signup who may end up without a seat.
    Non-hot sessions cap the walk-up route by a configured share so the two
    routes never promise more than the available seats.
    """
    capacity = translation_capacity(course_slot)
    available, considered, excluded = available_seats(course_slot, need)
    hot = is_hot_session(course_slot, need, policy)
    protected = min(policy.hot_reserved_seats, available) if hot else 0

    directed_demand = max(0, remaining_directed)
    walkup_demand = max(0, remaining_walkup)
    if hot:
        # Directed reservations own the protected block; any overflow draws on
        # the shared remainder. Walk-up can never touch the protected block.
        directed = min(directed_demand, available)
        walkup_pool = max(0, available - protected)
        # Seats a directed booking takes beyond the block also reduce walk-up room.
        walkup_pool = max(0, walkup_pool - max(0, directed - protected))
    else:
        directed = min(directed_demand, available)
        walkup_pool = available - directed
        walkup_pool = min(walkup_pool, int(available * policy.walkup_share_limit + 1e-9))
    walkup = min(walkup_demand, walkup_pool)

    checks = ['hot-reservation' if hot else 'walkup-open']
    if directed < directed_demand:
        checks.append('directed-demand-unmet')
    if walkup < walkup_demand:
        checks.append('walkup-demand-unmet')

    return TranslationAllocation(
        opening_session=course_slot['id'],
        row_version=integer(course_slot.get('_revision'), '_revision', 1),
        lecture_title=course_slot.get('lecture_title', course_slot['id']),
        starts_at=integer(course_slot.get('starts_at'), 'starts_at'),
        translation_capacity=capacity,
        available_translation_seats=available,
        is_hot_session=hot,
        directed_reserved=protected,
        directed_seats=directed,
        walkup_seats=walkup,
        considered_observations=considered,
        excluded_observations=excluded,
        checks=tuple(checks),
    )
