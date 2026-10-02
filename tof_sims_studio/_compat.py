"""Small standard-library compatibility helpers for supported Python versions."""
from __future__ import annotations

try:
    from enum import StrEnum
except ImportError:  # Python 3.10
    from enum import Enum

    class StrEnum(str, Enum):
        """String-valued enum with the Python 3.11 string/format contract."""

        def __new__(cls, *values):
            if len(values) > 3:
                raise TypeError("StrEnum accepts at most three string-constructor arguments")
            if len(values) == 1 and not isinstance(values[0], str):
                raise TypeError("StrEnum values must be strings")
            if len(values) >= 2 and not isinstance(values[1], str):
                raise TypeError("StrEnum encoding must be a string")
            if len(values) == 3 and not isinstance(values[2], str):
                raise TypeError("StrEnum errors argument must be a string")
            value = str(*values)
            member = str.__new__(cls, value)
            member._value_ = value
            return member

        __str__ = str.__str__
        __format__ = str.__format__

        @staticmethod
        def _generate_next_value_(name, start, count, last_values):
            return name.lower()
