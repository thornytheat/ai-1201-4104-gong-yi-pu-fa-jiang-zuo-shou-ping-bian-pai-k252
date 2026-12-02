from dataclasses import dataclass, field

from ..contracts import Rejected, finite, integer

READY = 'translation-slate-issued'
REJECTED = 'translation-slate-refused'
SUBJECT_FIELD = 'opening_session'

# Reasons that mean the session must never appear on a handoff slate.
BLOCKING_REASONS = frozenset((
    'closed-record',
    'malformed-state',
    'invalid-effective-window',
    'outside-effective-window',
    'out-of-area',
    'suspended-record',
    'administrative-hold',
    'operator-hold',
    'session-already-started',
    'inconsistent-seat-count',
    'inconsistent-translation-count',
))

# Reasons that only matter once a session is otherwise placeable.
CAPACITY_REASONS = frozenset((
    'expected-turnout-over-capacity',
    'insufficient-translation-capacity',
))


@dataclass(frozen=True)
class TranslationPolicy:
    hot_session_window_seconds: int
    hot_reserved_seats: int
    walkup_share_limit: float

    @classmethod
    def from_rules(cls, talk_rules):
        window = integer(talk_rules.get('translation_hot_window_seconds', 3600),
                         'translation_hot_window_seconds', 0, 604800)
        reserved = integer(talk_rules.get('translation_hot_reserved_seats', 2),
                           'translation_hot_reserved_seats', 0, 40)
        share = finite(talk_rules.get('translation_walkup_share_limit', 0.5),
                       'translation_walkup_share_limit', 0.0, 1.0)
        return cls(window, reserved, share)


@dataclass(frozen=True)
class TranslationNeed:
    talk_as_of: int
    talk_area: str
    directed_needed: int
    walkup_needed: int
    actor_administrator: bool

    @classmethod
    def from_options(cls, attendance_need):
        options = attendance_need.options
        translation = options.get('translation_booking', {})
        if not isinstance(translation, dict):
            raise Rejected('invalid-translation-booking', 'translation_booking must be an object')
        unknown = translation.keys() - {'directed_requests', 'walkup_requests'}
        if unknown:
            raise Rejected('invalid-translation-booking',
                           'unsupported translation_booking fields: ' + ', '.join(sorted(unknown)))
        directed = integer(translation.get('directed_requests', 0), 'directed_requests', 0, 100_000)
        walkup = integer(translation.get('walkup_requests', 0), 'walkup_requests', 0, 100_000)
        area = options.get('neighborhood', '')
        if not isinstance(area, str) or not area.strip():
            raise Rejected('invalid-area', 'neighborhood must be a short string')
        return cls(attendance_need.talk_as_of, area.strip().casefold(), directed, walkup,
                   attendance_need.actor.administrator)


@dataclass(frozen=True)
class SessionVerdict:
    code: str | None = None
    details: tuple[str, ...] = ()

    @property
    def usable(self):
        return self.code is None


@dataclass(frozen=True)
class TranslationAllocation:
    opening_session: str
    row_version: int
    lecture_title: str
    starts_at: int
    translation_capacity: int
    available_translation_seats: int
    is_hot_session: bool
    directed_reserved: int
    directed_seats: int
    walkup_seats: int
    considered_observations: tuple[dict, ...]
    excluded_observations: int
    checks: tuple[str, ...] = ()

    def as_dict(self):
        return {
            SUBJECT_FIELD: self.opening_session,
            'row_version': self.row_version,
            'lecture_title': self.lecture_title,
            'starts_at': self.starts_at,
            'translation_capacity': self.translation_capacity,
            'available_translation_seats': self.available_translation_seats,
            'is_hot_session': self.is_hot_session,
            'directed_reserved': self.directed_reserved,
            'directed_seats': self.directed_seats,
            'walkup_seats': self.walkup_seats,
            'considered_observations': list(self.considered_observations),
            'excluded_observations': self.excluded_observations,
            'checks': list(self.checks),
        }


@dataclass(frozen=True)
class TranslationSlate:
    state: str
    at: int
    request_id: str
    release: int
    items: tuple[TranslationAllocation, ...]
    reasons: dict[str, int] = field(default_factory=dict)
    directed_needed: int = 0
    walkup_needed: int = 0
    directed_offered: int = 0
    walkup_offered: int = 0
