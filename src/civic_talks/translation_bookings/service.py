from collections import Counter

from ..contracts import Rejected
from .allocation import allocate, evaluate_session
from .contracts import (
    BLOCKING_REASONS,
    CAPACITY_REASONS,
    READY,
    REJECTED,
    TranslationAllocation,
    TranslationNeed,
    TranslationPolicy,
    TranslationSlate,
)


def build_translation_slate(talk_edition, attendance_need):
    need = TranslationNeed.from_options(attendance_need)
    policy = TranslationPolicy.from_rules(talk_edition.talk_rules)
    reasons = Counter()
    candidates = []

    for course_slot in talk_edition.course_slot_records:
        verdict = evaluate_session(course_slot, need)
        if verdict.usable:
            candidates.append(course_slot)
        else:
            reasons[verdict.code] += 1

    blocking = {code for code in reasons if code in BLOCKING_REASONS or code.startswith('malformed-')}
    capacity = {code for code in reasons if code in CAPACITY_REASONS}
    unknown = {code for code in reasons if code not in blocking and code not in capacity}

    # Refuse the whole session arrangement when attendance exceeds room capacity
    # or translation capacity cannot serve anyone.
    if capacity:
        return TranslationSlate(
            state=REJECTED,
            at=need.talk_as_of,
            request_id=attendance_need.talk_token,
            release=talk_edition.talk_edition_id,
            items=(),
            reasons=dict(sorted(reasons.items())),
            directed_needed=need.directed_needed,
            walkup_needed=need.walkup_needed,
        )
    if unknown:
        raise Rejected('unclassified-translation-verdict',
                       'a session produced an unrecognized verdict: ' + ', '.join(sorted(unknown)), 500)

    allocations, remaining_directed, remaining_walkup = _assign(
        candidates, need, policy, reasons,
    )

    state = REJECTED if not allocations and blocking else READY
    return TranslationSlate(
        state=state,
        at=need.talk_as_of,
        request_id=attendance_need.talk_token,
        release=talk_edition.talk_edition_id,
        items=tuple(allocations),
        reasons=dict(sorted(reasons.items())),
        directed_needed=need.directed_needed,
        walkup_needed=need.walkup_needed,
        directed_offered=need.directed_needed - remaining_directed,
        walkup_offered=need.walkup_needed - remaining_walkup,
    )


def _assign(candidates, need, policy, reasons):
    # Deterministic processing order: soonest starting lecture first, then id,
    # so the same catalog always yields the same seat decision.
    ordered = sorted(candidates, key=lambda record: (record['starts_at'], record['id']))
    allocations = []
    remaining_directed = need.directed_needed
    remaining_walkup = need.walkup_needed
    for course_slot in ordered:
        if remaining_directed <= 0 and remaining_walkup <= 0:
            reasons['translation-demand-fully-served'] += 1
            continue
        allocation = allocate(course_slot, need, policy, remaining_directed, remaining_walkup)
        # A hot session that only holds a protected block stays on the handoff
        # slate: those seats are reserved for directed residents and stay empty
        # on a no-show rather than being promised to walk-up signups.
        if allocation.directed_seats == 0 and allocation.walkup_seats == 0:
            if allocation.directed_reserved > 0:
                checks = set(allocation.checks)
                checks.add('protected-block-awaiting-directed')
                allocation = TranslationAllocation(
                    **{**allocation.__dict__, 'checks': tuple(sorted(checks))})
            else:
                reasons['no-translation-seat-left'] += 1
                continue
        _conserve(allocation)
        remaining_directed -= allocation.directed_seats
        remaining_walkup -= allocation.walkup_seats
        allocations.append(allocation)
    return allocations, max(0, remaining_directed), max(0, remaining_walkup)


def _conserve(allocation):
    total = allocation.directed_seats + allocation.walkup_seats
    if total > allocation.available_translation_seats or total > allocation.translation_capacity:
        raise Rejected('translation-over-allocation',
                       'the two routes promised more seats than the session provides', 500)
    if allocation.directed_seats < 0 or allocation.walkup_seats < 0:
        raise Rejected('negative-translation-allocation', 'a route cannot receive negative seats', 500)


def serialize_slate(slate):
    return {
        'state': slate.state,
        'at': slate.at,
        'request_id': slate.request_id,
        'release': slate.release,
        'reasons': slate.reasons,
        'translation_demand': {
            'directed_requests': slate.directed_needed,
            'walkup_requests': slate.walkup_needed,
            'directed_offered': slate.directed_offered,
            'walkup_offered': slate.walkup_offered,
        },
        'items': [allocation.as_dict() for allocation in slate.items],
    }
