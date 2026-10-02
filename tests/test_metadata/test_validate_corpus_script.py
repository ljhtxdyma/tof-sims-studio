"""Corpus audit failures must stay visible and must not invent ion polarity."""
from types import SimpleNamespace

import pytest

from scripts import validate_corpus


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "nan"])
def test_cli_rejects_nonpositive_or_fractional_sample_counts(value):
    with pytest.raises(SystemExit) as exc:
        validate_corpus.main(["--n", value])
    assert exc.value.code == 2


@pytest.mark.parametrize("value", [0, -1, 1.5, True])
def test_direct_validator_checks_count_before_reading_files(tmp_path, value):
    with pytest.raises(ValueError, match="positive integer"):
        validate_corpus.validate(tmp_path, value, 3.0)


def test_unknown_polarity_cannot_be_guessed_from_filename(tmp_path, monkeypatch, capsys):
    (tmp_path / "misleading_Neg.raw").write_bytes(b"synthetic")
    monkeypatch.setattr(validate_corpus.PhiRawReader, "read_header", lambda self, path: {})
    def unexpected(*args, **kwargs):
        pytest.fail("unknown polarity must stop before spectrum construction")
    monkeypatch.setattr(validate_corpus.PA, "build_total_spectrum_summary", unexpected)
    assert validate_corpus.validate(tmp_path, 1, 3.0) == 1
    assert "RAW header does not declare a known ion polarity" in capsys.readouterr().out


@pytest.mark.parametrize("fields,polarity", [({"Polarity": "Negative"}, "Negative"),
    ({"SecIonPolarity": "+"}, "Positive")])
def test_public_calibration_receives_actual_header_polarity(tmp_path, monkeypatch, fields, polarity):
    (tmp_path / "misleading_name.raw").write_bytes(b"synthetic")
    monkeypatch.setattr(validate_corpus.PhiRawReader, "read_header", lambda self, path: fields)
    summary = object()
    monkeypatch.setattr(validate_corpus.PA, "build_total_spectrum_summary", lambda *a, **kw: summary)
    calls = []
    def annotate(value, **kwargs):
        calls.append((value, kwargs))
        return SimpleNamespace(calibration={"status": "applied", "rms_residual_ppm": 12.0})
    monkeypatch.setattr(validate_corpus.PA, "annotate_spectrum_summary", annotate)
    assert validate_corpus.validate(tmp_path, 1, 4.0) == 0
    assert calls == [(summary, {"polarity": polarity, "snr": 4.0, "annotate_top_n": 0})]


def test_unapplied_calibration_returns_failure(tmp_path, monkeypatch):
    (tmp_path / "sample.raw").write_bytes(b"synthetic")
    monkeypatch.setattr(validate_corpus.PhiRawReader, "read_header", lambda self, path: {"Polarity": "Positive"})
    monkeypatch.setattr(validate_corpus.PA, "build_total_spectrum_summary", lambda *a, **kw: object())
    monkeypatch.setattr(validate_corpus.PA, "annotate_spectrum_summary", lambda *a, **kw:
                        SimpleNamespace(calibration={"status": "not_applied", "reason": "no anchors"}))
    assert validate_corpus.validate(tmp_path, 1, 3.0) == 1


def test_parse_error_returns_failure(tmp_path, monkeypatch):
    (tmp_path / "corrupt.raw").write_bytes(b"synthetic")
    def bad_header(self, path):
        raise ValueError("corrupt header")
    monkeypatch.setattr(validate_corpus.PhiRawReader, "read_header", bad_header)
    assert validate_corpus.validate(tmp_path, 1, 3.0) == 1
