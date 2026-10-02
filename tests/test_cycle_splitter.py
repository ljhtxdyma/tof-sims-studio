import struct


from tof_sims_studio.core.cycle_splitter import split_by_cycles

_TIME_TICK_WRAP = 0x04000000


def _make_ion(time_tick: int, x: int, y: int) -> bytes:
    status = 0x20 + (time_tick // _TIME_TICK_WRAP)
    time_word = (status << 26) | (time_tick & 0x03FFFFFF)
    pixel_word = (y << 11) | (x & 0xFF)
    return struct.pack("<II", time_word, pixel_word)


def _make_marker(event_code: int = 0x01) -> bytes:
    """Non-ion event used as cycle boundary marker."""
    time_word = (event_code << 26) | 0xFFFF
    pixel_word = 0
    return struct.pack("<II", time_word, pixel_word)


class TestSplitByCycles:
    def test_single_cycle(self):
        """No markers = single cycle."""
        data = _make_ion(100, 0, 0) + _make_ion(200, 1, 1)
        cycles = split_by_cycles(data, n_cycles=1)
        assert len(cycles) == 1
        assert len(cycles[0]) == 8 * 2  # 2 records × 8 bytes

    def test_two_cycles_with_markers(self):
        """Markers split data into 2 cycles."""
        data = (
            _make_ion(100, 0, 0)
            + _make_marker()
            + _make_ion(200, 1, 1)
        )
        cycles = split_by_cycles(data, n_cycles=2)
        assert len(cycles) == 2
        assert len(cycles[0]) == 8  # 1 record
        assert len(cycles[1]) == 8  # 1 record

    def test_three_cycles(self):
        data = (
            _make_ion(100, 0, 0)
            + _make_marker()
            + _make_ion(200, 1, 1)
            + _make_marker()
            + _make_ion(300, 2, 2)
        )
        cycles = split_by_cycles(data, n_cycles=3)
        assert len(cycles) == 3

    def test_overflow_ion_status_is_not_cycle_marker(self):
        data = _make_ion(100, 0, 0) + _make_ion(_TIME_TICK_WRAP + 200, 1, 1)

        cycles = split_by_cycles(data, n_cycles=2)

        assert len(cycles) == 1
        assert cycles[0] == data

    def test_preserves_raw_bytes(self):
        """Each cycle chunk preserves raw bytes for downstream parsing."""
        ion = _make_ion(100, 5, 10)
        data = ion + _make_marker() + ion
        cycles = split_by_cycles(data, n_cycles=2)
        assert cycles[0] == ion
        assert cycles[1] == ion

    def test_numpy_path_many_records(self):
        """The numpy acceleration path triggers for >1000 records."""
        data = b""
        for i in range(500):
            data += _make_ion(i * 100, i % 256, (i // 256) % 256)
        data += _make_marker()
        for i in range(500):
            data += _make_ion(i * 100 + 50000, i % 256, (i // 256) % 256)

        cycles = split_by_cycles(data, n_cycles=2)
        assert len(cycles) == 2
        # First cycle has 500 ion records
        assert len(cycles[0]) == 500 * 8
        # Second cycle has 500 ion records
        assert len(cycles[1]) == 500 * 8

    def test_empty_data(self):
        cycles = split_by_cycles(b"", n_cycles=2)
        assert cycles == [b""]
