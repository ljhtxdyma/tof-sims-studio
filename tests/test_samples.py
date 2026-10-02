from pathlib import Path
import re

from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader


def test_small_sample_fixture_points_to_examples(sample_raw_small):
    assert sample_raw_small.name == "009_TOF_Pos_Sample_led-Sapphire.raw"
    assert sample_raw_small.parts[-2] == "Examples"
    assert sample_raw_small.exists()
    assert sample_raw_small.stat().st_size > 10_000_000


def test_large_sample_fixture_points_to_examples(sample_raw_large):
    assert sample_raw_large.name == "008_TOF_Pos_Sample_led-Sapphire.raw"
    assert sample_raw_large.parts[-2] == "Examples"
    assert sample_raw_large.exists()
    assert sample_raw_large.stat().st_size > 400_000_000


def test_sample_fixtures_point_to_examples_in_conftest():
    conftest_path = Path(__file__).resolve().parent / "conftest.py"
    text = conftest_path.read_text(encoding="utf-8")

    small_pattern = re.compile(
        r"def\s+sample_raw_small\s*\([^\)]*\):[\s\S]*?"
        r"project_root\s*/\s*([\"'])Examples\1\s*/\s*([\"'])009_TOF_Pos_Sample_led-Sapphire\.raw\2",
        re.MULTILINE,
    )
    large_pattern = re.compile(
        r"def\s+sample_raw_large\s*\([^\)]*\):[\s\S]*?"
        r"project_root\s*/\s*([\"'])Examples\1\s*/\s*([\"'])008_TOF_Pos_Sample_led-Sapphire\.raw\2",
        re.MULTILINE,
    )

    assert small_pattern.search(text), (
        "sample_raw_small fixture must target Examples/009_TOF_Pos_Sample_led-Sapphire.raw"
    )
    assert large_pattern.search(text), (
        "sample_raw_large fixture must target Examples/008_TOF_Pos_Sample_led-Sapphire.raw"
    )


def test_large_sample_header_identifies_depth_profile(sample_raw_large):
    reader = PhiRawReader()
    header = reader.read_header(sample_raw_large)
    assert header["Acquire Type"] == "Phased Profile"
    assert int(header["Cycles"]) == 120
    assert int(header["NoSputCycles"]) == 410
    assert int(header["NoFrames"]) == 410
    metadata = DatasetMetadata.from_phi_raw(header)
    assert metadata.is_depth_profile
    assert metadata.n_cycles == 410
    assert metadata.image_shape == (256, 256)


def test_reference_exports_directory_documented(project_root):
    readme = project_root / "reference_exports" / "README.md"
    assert readme.exists()
    text = readme.read_text(encoding="utf-8")
    assert "TOF-DR" in text
    assert "TIC" in text
    assert "total spectrum" in text
    assert "009_TOF_Pos_Sample_led-Sapphire" in text
    assert "008_TOF_Pos_Sample_led-Sapphire" in text
    assert "tic/" in text
    assert "total_spectrum/" in text
    assert "ion_images/" in text
    assert "roi/" in text
    assert "depth_profiles/" in text
    assert "reports/" in text
