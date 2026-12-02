"""翻译席位双路编排。"""

from .contracts import (
    BLOCKING_REASONS,
    CAPACITY_REASONS,
    READY,
    REJECTED,
    SessionVerdict,
    TranslationAllocation,
    TranslationNeed,
    TranslationPolicy,
    TranslationSlate,
)
from .service import build_translation_slate, serialize_slate

__all__ = (
    'BLOCKING_REASONS',
    'CAPACITY_REASONS',
    'READY',
    'REJECTED',
    'SessionVerdict',
    'TranslationAllocation',
    'TranslationNeed',
    'TranslationPolicy',
    'TranslationSlate',
    'build_translation_slate',
    'serialize_slate',
)
