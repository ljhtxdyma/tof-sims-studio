import json
import re
from html import unescape
from html.parser import HTMLParser

import pytest

from tof_sims_studio.reporting import render_html_report


class _ReportImages(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchor = None
        self.images = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a":
            self.anchor = values
        elif tag == "img":
            self.images.append((values, self.anchor))

    def handle_endtag(self, tag):
        if tag == "a":
            self.anchor = None


def test_every_report_figure_opens_its_validated_original_accessibly(tmp_path):
    paths = [f"figures/image_{index}.png" for index in range(7)]
    label = '<Candidate "Al+">'
    returned = render_html_report(
        tmp_path / "report.html", title="Image evidence", manifest={}, qc_summary={}, warnings=[],
        artifacts={
            "tic": paths[0], "total_spectrum": paths[1],
            "ion_image_renders": [{"path": paths[2], "ion_label": label, "mass": 27}],
            "ion_volume_renders": [{"png": paths[3], "ion_label": label, "mass": 27}],
            "depth_tic": paths[4],
            "depth_peak_curves": [{"path": paths[5], "mass": 27}],
            "depth_representative_images": [{"path": paths[6], "cycle": 0}],
        },
    )
    html = returned.read_text(encoding="utf-8")
    parser = _ReportImages()
    parser.feed(html)
    assert {image["src"] for image, _ in parser.images} == set(paths)
    assert len(parser.images) == len(paths)
    for image, anchor in parser.images:
        assert anchor is not None
        assert anchor["href"] == image["src"]
        assert anchor["target"] == "_blank"
        assert set(anchor["rel"].split()) >= {"noopener", "noreferrer"}
        assert anchor["aria-label"] == f"Open original image in a new tab: {image['alt']}"
    assert "<Candidate" not in html
    assert label in [image["alt"].replace("Ion image ", "").split(" m/z")[0]
                     for image, _ in parser.images]
    assert html.count("Open original image &#8599;") == len(paths)


@pytest.mark.parametrize("unsafe_path", ["../outside.png", "https://invalid/image.png",
                                       "javascript:alert(1)", "//invalid/image.png"])
def test_open_original_image_never_introduces_unsafe_links(tmp_path, unsafe_path):
    returned = render_html_report(
        tmp_path / "report.html", title="Unsafe image", manifest={}, qc_summary={}, warnings=[],
        artifacts={"tic": unsafe_path, "total_spectrum": unsafe_path,
                   "ion_image_renders": [{"path": unsafe_path}],
                   "ion_volume_renders": [{"png": unsafe_path}],
                   "depth_tic": unsafe_path},
    )
    html = returned.read_text(encoding="utf-8")
    parser = _ReportImages()
    parser.feed(html)
    assert parser.images == []
    assert 'class="figure-image-link"' not in html
    assert unsafe_path not in html


def test_long_report_fields_and_candidate_captions_keep_complete_evidence(tmp_path):
    source = "E:/" + "long_source_" * 90 + ".raw"
    label = "候选分子式" + "C123H456N78O90" * 50 + "<unresolved>"
    returned = render_html_report(
        tmp_path / "report.html", title=label, manifest={"source": source}, qc_summary={},
        warnings=["Calibration uncertain"],
        artifacts={"ion_image_renders": [{"path": "figures/long_label.png",
                   "ion_label": label, "display_window": [26.97, 26.99],
                   "total_counts": 1073241, "n_cycles": 410,
                   "all_cycles": True,
                   "integration_method": "inclusive_raw_event_mass_bounds"}]},
    )
    html = returned.read_text(encoding="utf-8")
    assert source in unescape(html)
    assert label in unescape(html)
    assert "displayed window [26.97, 26.99] amu" in html
    assert "total counts: 1073241" in html
    assert "all 410 cycles, exact RAW events" in html
    assert "<unresolved>" not in html


def test_render_html_report_contains_core_sections(tmp_path):
    report_path = tmp_path / "nested" / "report.html"
    returned = render_html_report(
        report_path,
        title="009_TOF_Pos_Sample_led-Sapphire",
        manifest={
            "project_name": "009_TOF_Pos_Sample_led-Sapphire",
            "data_type": "spectrum",
            "status": "completed",
        },
        qc_summary={
            "checks": {"header_ok": True, "valid_event_fraction": 0.75},
            "warnings": [],
        },
        artifacts={
            "tic": "figures/overview/tic.png",
            "total_spectrum": "figures/overview/total_spectrum.png",
            "peaks": "tables/peaks.csv",
        },
        warnings=[],
    )

    assert returned == report_path
    assert report_path.exists()
    assert report_path.parent.exists()
    html = report_path.read_text(encoding="utf-8")
    assert "TOF-SIMS Studio" in html
    assert "Executive Summary" in html
    assert "QC Summary" in html
    assert "Overview" in html
    assert "figures/overview/tic.png" in html
    assert "figures/overview/total_spectrum.png" in html
    assert "tables/peaks.csv" in html
    assert '<a href="tables/peaks.csv">' in html or '<a href="tables/peaks.csv" ' in html
    assert "Warnings" in html
    assert "Methods" in html


def test_render_html_report_renders_warnings_and_escapes_inputs(tmp_path):
    report_path = tmp_path / "escaped" / "report.html"
    returned = render_html_report(
        report_path,
        title='<img src="x" onerror="alert(1)">',
        manifest={"project_name": '<script>alert("x")</script>'},
        qc_summary={"note": "<b>bad</b>", "checks": {"good": True}},
        artifacts={"tic": '<script>"img"</script>', "peaks": 'tables/peaks.csv" onclick="alert(1)'},
        warnings=[
            "<script>alert('oops')</script>",
            {"severity": "high", "details": "<b>Potential</b> issue"},
        ],
    )

    html = returned.read_text(encoding="utf-8")
    assert "<script>" not in html
    assert '<script>alert("x")</script>' not in html
    assert "<img src=\"x\" onerror=\"alert(1)\">" not in html
    assert "&lt;img src=&quot;x&quot; onerror=&quot;alert(1)&quot;&gt;" in html
    assert "&lt;script&gt;" in html
    assert "&lt;b&gt;bad&lt;/b&gt;" in html
    assert "Potential" in html
    assert "<a href=" not in html
    assert "Artifact omitted: unsafe path" in html
    assert returned.parent.exists()


def test_report_keeps_warnings_and_figures_before_collapsed_raw_evidence(tmp_path):
    from html import unescape

    evidence = {"checks": {"header_ok": False},
                "metadata": {"raw_header": {"note": "<raw evidence>"}}}
    path = render_html_report(
        tmp_path / "report.html", title="PET 512", manifest={"source": "source.raw"},
        qc_summary=evidence,
        artifacts={"tic": "figures/tic.png", "total_spectrum": "figures/spectrum.png"},
        warnings=["Calibration was not applied"],
    )
    html = path.read_text(encoding="utf-8")
    assert html.index("<h2>Warnings</h2>") < html.index("<h2>Overview</h2>")
    assert html.index("Calibration was not applied") < html.index('src="figures/tic.png"')
    assert html.index("<h2>Overview</h2>") < html.index("<h2>Executive Summary</h2>")
    block = re.search(r'<details class="qc-evidence"([^>]*)>(.*?)</details>', html, re.S)
    assert block is not None and "open" not in block.group(1)
    assert "<summary>" in block.group(2)
    encoded = re.search(r"<pre>(.*?)</pre>", block.group(2), re.S).group(1)
    assert json.loads(unescape(encoded)) == evidence
    assert "<raw evidence>" not in html


def test_report_exposes_exact_ion_images_and_auditable_windows(tmp_path):
    path = render_html_report(
        tmp_path / "report.html", title="PMMA", manifest={}, qc_summary={}, warnings=[],
        artifacts={
            "ion_images_json": "tables/ion_images.json",
            "ion_image_renders": [{
                "path": "figures/ion_images/peak.png", "mass": 85.033,
                "ion_label": "<candidate>", "display_window": [84.89, 85.17],
                "total_counts": 75756, "n_cycles": 123,
                "all_cycles": True,
                "integration_method": "inclusive_raw_event_mass_bounds",
                "invalid_spatial_events": 2,
            }],
        },
    )
    html = path.read_text(encoding="utf-8")
    assert 'src="figures/ion_images/peak.png"' in html
    assert 'href="tables/ion_images.json"' in html
    assert "displayed window [84.89, 85.17] amu" in html
    assert "total counts: 75756" in html
    assert "all 123 cycles, exact RAW events" in html
    assert "unprojected events: 2" in html
    assert "&lt;candidate&gt;" in html and "<candidate>" not in html


def test_report_distinguishes_histogram_images_and_rejects_unsafe_artifacts(tmp_path):
    path = render_html_report(
        tmp_path / "report.html", title="processed", manifest={}, qc_summary={}, warnings=[],
        artifacts={
            "ion_images_json": "../outside.json",
            "ion_image_renders": [None, {"path": "https://invalid/ion.png"}, {
                "path": "figures/processed.png", "mass": 27, "cycle": 0,
                "integration_method": "dataset_histogram_mass_bins",
                "total_counts": 1.25,
            }],
        },
    )
    html = path.read_text(encoding="utf-8")
    assert 'src="figures/processed.png"' in html
    assert "current dataset mass bins, cycle 0" in html
    assert "total counts: 1.25" in html
    assert "exact RAW events" not in html
    assert "https://invalid" not in html and "../outside.json" not in html
    assert "Artifact omitted: unsafe path" in html


def test_render_html_report_contains_depth_profile_section(tmp_path):
    report_path = tmp_path / "depth" / "report.html"
    returned = render_html_report(
        report_path,
        title="008_TOF_Pos_Sample_led-Sapphire",
        manifest={
            "project_name": "008_TOF_Pos_Sample_led-Sapphire",
            "data_type": "depth_profile",
            "status": "completed_with_warnings",
        },
        qc_summary={"checks": {"header_ok": True}},
        artifacts={
            "total_spectrum": "figures/overview/total_spectrum.png",
            "peaks": "tables/peaks.csv",
            "depth_tic": "figures/depth/tic_by_cycle.png",
            "depth_tic_csv": "tables/depth_tic_by_cycle.csv",
            "depth_cycle_forensics_csv": "tables/depth_cycle_forensics.csv",
            "depth_cycle_forensics_json": "tables/depth_cycle_forensics.json",
            "depth_peaks_csv": "tables/depth_peaks.csv",
            "depth_peak_curves_csv": "tables/depth_peak_curves.csv",
            "depth_peak_curves": [
                {"mass": 27.0, "path": "figures/depth/peak_01_depth_curve.png"}
            ],
            "depth_representative_images": [
                {"cycle": 0, "path": "figures/depth/cycle_000_tic.png"}
            ],
            "depth_segmentation": {
                "status": "estimated",
                "strategy": "header_cycles_record_windows_v1",
            },
        },
        warnings=[],
    )

    html = returned.read_text(encoding="utf-8")
    assert "Depth Profile" in html
    assert "figures/depth/tic_by_cycle.png" in html
    assert "figures/depth/peak_01_depth_curve.png" in html
    assert "figures/depth/cycle_000_tic.png" in html
    assert "tables/depth_cycle_forensics.csv" in html
    assert "tables/depth_cycle_forensics.json" in html
    assert "Segmentation Evidence" in html
    assert "header_cycles_record_windows_v1" in html


def test_render_html_report_links_raw_test_info_artifacts(tmp_path):
    report_path = tmp_path / "metadata" / "report.html"

    returned = render_html_report(
        report_path,
        title="003_Pos_1_#20260609",
        manifest={"project_name": "003_Pos_1_#20260609"},
        qc_summary={"checks": {"header_ok": True}},
        artifacts={
            "raw_test_info_json": "metadata/raw_test_info.json",
            "raw_test_info_txt": "metadata/raw_test_info.txt",
        },
        warnings=[],
    )

    html = returned.read_text(encoding="utf-8")
    assert "Acquisition Metadata" in html
    assert "metadata/raw_test_info.json" in html
    assert "metadata/raw_test_info.txt" in html


def test_render_html_report_contains_tofdr_knowledge_asset_section(tmp_path):
    report_path = tmp_path / "knowledge" / "report.html"

    returned = render_html_report(
        report_path,
        title="009_TOF_Pos_Sample_led-Sapphire",
        manifest={"project_name": "009_TOF_Pos_Sample_led-Sapphire"},
        qc_summary={"checks": {"header_ok": True}},
        artifacts={
            "tofdr_learning_assets": {
                "status": "metadata_verified_feature_mapping_pending",
                "model_count": 10,
                "mass_window_count": 717,
            },
            "tofdr_reference_library": {
                "status": "headers_indexed_spectrum_decoder_pending",
                "spectra_count": 926,
                "structure_count": 910,
            },
            "reference_spectrum_matches": "tables/reference_spectrum_matches.csv",
        },
        warnings=[],
    )

    html = returned.read_text(encoding="utf-8")
    assert "TOF-DR Knowledge Assets" in html
    assert "10" in html
    assert "717" in html
    assert "926" in html
    assert "headers_indexed_spectrum_decoder_pending" in html
    assert "tables/reference_spectrum_matches.csv" in html


@pytest.mark.parametrize(
    "artifact_value",
    [
        "javascript:alert(1)",
        "data:text/html,window.alert(1)",
        "http://malicious.example/x",
        "https://malicious.example/x",
        "file:///tmp/x.png",
        "//attacker/x",
        "C:\\\\temp\\\\x.png",
        "C:/temp/x.png",
        "/tmp/x.png",
        "\\\\server\\\\share\\\\x.png",
    ],
)
def test_render_html_report_rejects_unsafe_artifact_paths(tmp_path, artifact_value):
    report_path = tmp_path / "dangerous" / "report.html"
    returned = render_html_report(
        report_path,
        title="unsafe artifact paths",
        manifest={"project_name": "demo"},
        qc_summary={"checks": {}},
        artifacts={
            "tic": artifact_value,
            "total_spectrum": artifact_value,
            "peaks": artifact_value,
        },
        warnings=[],
    )

    html = returned.read_text(encoding="utf-8")
    for attr_value in re.findall(r'(?:src|href)="([^"]*)"', html):
        assert artifact_value not in attr_value
    assert 'src="' not in html or "Artifact omitted: unsafe path" in html
    assert "Artifact omitted: unsafe path" in html


class TestMethodsSectionReadsRealArtifacts:
    """The Methods section must state what the run did, never the opposite."""

    @staticmethod
    def _render(tmp_path, artifacts, manifest=None, qc_summary=None):
        from tof_sims_studio.reporting.html_report import render_html_report

        out = render_html_report(
            tmp_path / "report.html",
            title="t",
            manifest=manifest or {},
            qc_summary=qc_summary or {},
            artifacts=artifacts,
            warnings=[],
        )
        return out.read_text(encoding="utf-8")

    def test_calibration_is_read_from_the_referenced_qc_file(self, tmp_path):
        # The artifact is a PATH, not an embedded dict. Guarding the read with
        # isinstance(dict) made the report claim no calibration had been applied
        # while qc/peak_annotation.json recorded status="applied".
        (tmp_path / "qc").mkdir()
        (tmp_path / "qc" / "peak_annotation.json").write_text(
            json.dumps(
                {
                    "mass_calibration": {
                        "status": "applied",
                        "rms_residual_ppm": 11.566,
                        "matched_lock_count": 6,
                    },
                    "peak_count": 30,
                    "unmatched_peak_count": 10,
                }
            ),
            encoding="utf-8",
        )

        html = self._render(tmp_path, {"peak_annotation_qc": "qc/peak_annotation.json"})

        assert "Lock-mass calibration applied" in html
        assert "6 anchor masses" in html
        assert "11.57 ppm" in html
        assert "no lock-mass re-calibration applied" not in html
        assert "30 peaks detected" in html
        assert "20 assigned formula candidates" in html

    def test_an_unreadable_record_says_unavailable_rather_than_denying_it(
        self, tmp_path
    ):
        html = self._render(tmp_path, {"peak_annotation_qc": "qc/missing.json"})

        assert "Calibration record unavailable" in html
        assert "no lock-mass re-calibration" not in html

    def test_data_source_uses_the_plural_manifest_key(self, tmp_path):
        html = self._render(
            tmp_path, {}, manifest={"input_files": ["C:/data/sample.raw"]}
        )

        assert "sample.raw" in html
