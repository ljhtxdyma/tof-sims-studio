import struct


from tof_sims_studio.core.event_parser import (
    IonEvent,
    TIME_TICK_WRAP,
    decode_record_words,
    parse_events_chunk,
    parse_events_numpy,
)


def _make_ion_event(time_tick: int, x: int, y: int) -> bytes:
    """Build an 8-byte ion event record."""
    status = 0x20 + (time_tick // TIME_TICK_WRAP)
    time_word = (status << 26) | (time_tick & 0x03FFFFFF)
    pixel_word = (y << 11) | (x & 0x7FF)
    return struct.pack("<II", time_word, pixel_word)


def _make_system_event(code: int) -> bytes:
    """Build an 8-byte system event (non-ion)."""
    time_word = (code << 26) | 0x01
    pixel_word = 0
    return struct.pack("<II", time_word, pixel_word)


class TestParseEventsChunk:
    def test_single_ion_event(self):
        record = _make_ion_event(time_tick=1000, x=10, y=20)
        events = parse_events_chunk(record)
        assert len(events) == 1
        assert events[0].time_tick == 1000
        assert events[0].x == 10
        assert events[0].y == 20

    def test_mixed_ion_and_system_events(self):
        data = (
            _make_ion_event(100, 0, 0)
            + _make_system_event(0x10)
            + _make_ion_event(200, 5, 5)
            + _make_ion_event(300, 255, 255)
        )
        events = parse_events_chunk(data)
        assert len(events) == 3
        assert events[0].time_tick == 100
        assert events[1].x == 5
        assert events[2].y == 255

    def test_invalid_pixel_word_filtered(self):
        time_word = 0x20 << 26 | 100
        pixel_word = 0x03000000
        data = struct.pack("<II", time_word, pixel_word)
        events = parse_events_chunk(data)
        assert len(events) == 0

    def test_overflow_ion_status_extends_time_tick(self):
        record = _make_ion_event(time_tick=TIME_TICK_WRAP + 1234, x=10, y=20)

        events = parse_events_chunk(record)
        ticks, xs, ys = parse_events_numpy(record)

        assert len(events) == 1
        assert events[0].time_tick == TIME_TICK_WRAP + 1234
        assert ticks.tolist() == [TIME_TICK_WRAP + 1234]
        assert xs.tolist() == [10]
        assert ys.tolist() == [20]

    def test_numpy_path_excludes_record_windows(self):
        records = (
            _make_ion_event(time_tick=100, x=1, y=1)
            + _make_ion_event(time_tick=200, x=2, y=2)
            + _make_ion_event(time_tick=300, x=3, y=3)
        )

        ticks, xs, ys = parse_events_numpy(
            records,
            record_start=10,
            excluded_record_windows=((11, 12),),
        )

        assert ticks.tolist() == [100, 300]
        assert xs.tolist() == [1, 3]
        assert ys.tolist() == [1, 3]

    def test_empty_chunk(self):
        events = parse_events_chunk(b"")
        assert len(events) == 0

    def test_numpy_path(self):
        """Test the numpy-accelerated path with enough records."""
        records = b""
        for i in range(100):
            records += _make_ion_event(time_tick=i * 10, x=i % 256, y=(i // 2) % 256)
        events = parse_events_chunk(records)
        assert len(events) == 100
        assert events[0].time_tick == 0
        assert events[99].time_tick == 990


class TestIonEvent:
    def test_dataclass_fields(self):
        ev = IonEvent(time_tick=500, x=10, y=20)
        assert ev.time_tick == 500
        assert ev.x == 10
        assert ev.y == 20


class TestDecodeRecordWords:
    """Tests for the shared raw bit-decode helper."""

    def test_decodes_status_tick_xy_for_valid_ion(self):
        import numpy as np

        # status 32 (0x20) << 26, tick=12345; x=10, y=20
        tw = np.array([(0x20 << 26) | 12345], dtype=np.uint32)
        pw = np.array([(20 << 11) | 10], dtype=np.uint32)
        status, tick, x, y, pix_ok, is_ion = decode_record_words(tw, pw)
        assert status[0] == 0x20
        assert tick[0] == 12345
        assert x[0] == 10
        assert y[0] == 20
        assert pix_ok[0]
        assert is_ion[0]

    def test_is_ion_false_for_non_ion_status(self):
        import numpy as np

        # status 0 (non-ion)
        tw = np.array([0 | 999], dtype=np.uint32)
        pw = np.array([10], dtype=np.uint32)
        _s, _t, _x, _y, _p, is_ion = decode_record_words(tw, pw)
        assert not is_ion[0]

    def test_is_ion_false_for_bad_pixel_word(self):
        import numpy as np

        from tof_sims_studio.config import PIXEL_WORD_LIMIT

        # status 32 but pixel word >= PIXEL_WORD_LIMIT
        tw = np.array([(0x20 << 26) | 100], dtype=np.uint32)
        pw = np.array([PIXEL_WORD_LIMIT + 1], dtype=np.uint32)
        _s, _t, _x, _y, pix_ok, is_ion = decode_record_words(tw, pw)
        assert not pix_ok[0]
        assert not is_ion[0]

    def test_status33_is_ion_and_tick_unwrapped(self):
        """decode_record_words does NOT apply the overflow wrap — callers do."""
        import numpy as np

        # status 33 (0x21), tick=100
        tw = np.array([(0x21 << 26) | 100], dtype=np.uint32)
        pw = np.array([10], dtype=np.uint32)
        status, tick, _x, _y, _p, is_ion = decode_record_words(tw, pw)
        assert status[0] == 0x21
        assert is_ion[0]  # status 33 is a valid ion
        assert tick[0] == 100  # raw tick, NOT 100 + 2^26
