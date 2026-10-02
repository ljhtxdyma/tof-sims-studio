import numpy as np
import pytest
import warnings

from tof_sims_studio import APP_COPYRIGHT
from tof_sims_studio.pipeline.figures import write_image_figure, write_spectrum_figure
from tof_sims_studio.reporting import export_static_report_pdf, export_static_report_pptx


def _write_artifacts(root):
    write_image_figure(
        np.arange(16).reshape(4, 4),
        root / "figures/overview/tic.png",
        title="TIC",
    )
    write_spectrum_figure(
        np.linspace(1, 5, 5),
        np.arange(5),
        root / "figures/overview/total_spectrum.png",
        title="Total Spectrum",
    )
    return {
        "tic": "figures/overview/tic.png",
        "total_spectrum": "figures/overview/total_spectrum.png",
        "peaks": "tables/peaks.csv",
    }


def test_export_static_report_pdf_creates_pdf(tmp_path):
    artifacts = _write_artifacts(tmp_path)
    output = export_static_report_pdf(
        tmp_path / "report.pdf",
        title="demo",
        manifest={"project_name": "demo", "status": "completed"},
        artifacts=artifacts,
        warnings=[],
        package_root=tmp_path,
    )

    assert output.exists()
    assert output.read_bytes().startswith(b"%PDF")


def test_export_static_report_pdf_supports_chinese_copyright_without_glyph_warnings(tmp_path):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        output = export_static_report_pdf(
            tmp_path / "copyright.pdf",
            title="demo",
            manifest={"copyright": APP_COPYRIGHT},
            artifacts={},
            warnings=[],
            package_root=tmp_path,
        )

    glyph_warnings = [str(item.message) for item in caught if "Glyph" in str(item.message)]
    assert output.exists()
    assert glyph_warnings == []


def test_export_static_report_pptx_creates_pptx(tmp_path):
    artifacts = _write_artifacts(tmp_path)
    output = export_static_report_pptx(
        tmp_path / "report.pptx",
        title="demo",
        manifest={"project_name": "demo", "status": "completed"},
        artifacts=artifacts,
        warnings=[{"message": "estimated"}],
        package_root=tmp_path,
    )

    assert output.exists()
    assert output.read_bytes().startswith(b"PK")


def test_exporters_ignore_unsafe_artifact_paths(tmp_path):
    artifacts = {
        "tic": "../outside.png",
        "total_spectrum": "C:/outside.png",
        "depth_peak_curves": [{"path": "javascript:alert(1)"}],
        "ion_image_renders": [{"path": "../outside.png"}, {"path": "C:/outside.png"},
                              {"path": "javascript:alert(1)"}],
    }

    pdf = export_static_report_pdf(
        tmp_path / "safe.pdf",
        title="demo",
        manifest={"project_name": "demo"},
        artifacts=artifacts,
        warnings=[],
        package_root=tmp_path,
    )
    pptx = export_static_report_pptx(
        tmp_path / "safe.pptx",
        title="demo",
        manifest={"project_name": "demo"},
        artifacts=artifacts,
        warnings=[],
        package_root=tmp_path,
    )

    assert pdf.exists()
    assert pptx.exists()


def test_2d_ion_images_reach_pdf_and_pptx_with_scope_and_counts(tmp_path, monkeypatch):
    from PIL import Image
    from matplotlib.backends.backend_pdf import PdfPages
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    Image.new("RGB", (64, 32), "red").save(tmp_path / "raw_image.png")
    Image.new("RGB", (32, 64), "green").save(tmp_path / "processed_image.png")
    artifacts = {"ion_image_renders": [
        {"path": "raw_image.png", "ion_label": "Al+", "mass": 27.,
         "integration_method": "inclusive_raw_event_mass_bounds", "all_cycles": True,
         "n_cycles": 410, "total_counts": 123456, "display_window": [26.9, 27.1]},
        {"path": "processed_image.png", "ion_label": "processed channel", "mass": 85.,
         "integration_method": "dataset_histogram_mass_bins", "all_cycles": False,
         "cycle": 0, "total_counts": 3.75},
    ]}
    text, image_count = [], []
    original = PdfPages.savefig

    def observe(pdf, figure=None, **kwargs):
        figure.canvas.draw()
        for item in figure.texts:
            text.append(item.get_text())
            bounds = item.get_window_extent(figure.canvas.get_renderer())
            assert bounds.x0 >= 0 and bounds.y0 >= 0
            assert bounds.x1 <= figure.bbox.width and bounds.y1 <= figure.bbox.height
        image_count.extend(image for ax in figure.axes for image in ax.images)
        return original(pdf, figure, **kwargs)

    monkeypatch.setattr(PdfPages, "savefig", observe)
    pdf = export_static_report_pdf(
        tmp_path / "ion_images.pdf", title="Ion evidence", manifest={}, artifacts=artifacts,
        warnings=[], package_root=tmp_path,
    )
    assert pdf.read_bytes().startswith(b"%PDF") and len(image_count) == 2
    pdf_text = "".join(text).replace("\n", "")
    pptx = export_static_report_pptx(
        tmp_path / "ion_images.pptx", title="Ion evidence", manifest={}, artifacts=artifacts,
        warnings=[], package_root=tmp_path,
    )
    presentation = Presentation(pptx)
    pptx_text = "".join(shape.text for slide in presentation.slides for shape in slide.shapes
                        if shape.has_text_frame).replace("\n", "")
    pictures = [shape for slide in presentation.slides for shape in slide.shapes
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(pictures) == 2
    assert {picture.image.blob for picture in pictures} == {
        (tmp_path / "raw_image.png").read_bytes(), (tmp_path / "processed_image.png").read_bytes(),
    }
    for rendered_text in (pdf_text, pptx_text):
        assert "2D Ion Image Al+ m/z 27.0" in rendered_text
        assert "exact RAW events, sum of all 410 cycles" in rendered_text
        assert "displayed window [26.9, 27.1] amu" in rendered_text
        assert "displayed window unavailable" in rendered_text
        assert "123456" in rendered_text
        assert "current dataset mass bins, cycle 0" in rendered_text
        assert "3.75" in rendered_text
    for slide in presentation.slides:
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0
            assert shape.left + shape.width <= presentation.slide_width
            assert shape.top + shape.height <= presentation.slide_height


def test_ion_image_collector_rejects_existing_external_paths_and_non_records(tmp_path):
    from PIL import Image
    from tof_sims_studio.reporting.static_exports import _collect_figure_artifacts

    package = tmp_path / "package"
    package.mkdir()
    Image.new("RGB", (8, 8), "red").save(tmp_path / "outside.png")
    Image.new("RGB", (8, 8), "blue").save(package / "safe.png")
    rows = [None, "safe.png", {"path": "../outside.png"},
            {"path": str(tmp_path / "outside.png")}, {"path": "file:../outside.png"},
            {"path": "safe.png", "mass": 12.}]
    collected = _collect_figure_artifacts(package, {"ion_image_renders": rows})
    assert len(collected) == 1
    assert collected[0][1] == package / "safe.png"


def test_pdf_export_leaves_nothing_behind_when_rendering_fails(tmp_path, monkeypatch):
    """A failed export must not leave a report that opens but has no figures.

    PdfPages finalizes the document in __exit__ even when the body raises, so the
    old direct-write exporter left a structurally valid report.pdf on disk while
    the pipeline simultaneously recorded "PDF export skipped".
    """
    import pytest
    import matplotlib.image

    artifacts = _write_artifacts(tmp_path)

    def boom(*args, **kwargs):
        raise OSError("simulated corrupt figure")

    monkeypatch.setattr(matplotlib.image, "imread", boom)

    with pytest.raises(OSError):
        export_static_report_pdf(
            tmp_path / "report.pdf",
            title="demo",
            manifest={"project_name": "demo"},
            artifacts=artifacts,
            warnings=[],
            package_root=tmp_path,
        )

    assert not (tmp_path / "report.pdf").exists()
    # and no staging residue either
    assert list(tmp_path.glob("report.pdf*")) == []


def test_pptx_export_leaves_nothing_behind_when_saving_fails(tmp_path, monkeypatch):
    import pytest
    from pptx import Presentation

    artifacts = _write_artifacts(tmp_path)

    def boom(self, *args, **kwargs):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(Presentation().__class__, "save", boom, raising=True)

    with pytest.raises(OSError):
        export_static_report_pptx(
            tmp_path / "report.pptx",
            title="demo",
            manifest={"project_name": "demo"},
            artifacts=artifacts,
            warnings=[],
            package_root=tmp_path,
        )

    assert list(tmp_path.glob("report.pptx*")) == []


def test_pptx_summary_preserves_long_paths_chinese_and_all_warnings_across_pages(tmp_path):
    from pptx import Presentation

    manifest = {
        "project_name": "钙钛矿样品 " * 8,
        "input_files": ["E:/实验数据/" + "完整的中文来源目录/" * 20 + "sample.raw"],
        **{f"evidence_{index}": f"unchanged-scientific-evidence-{index}" for index in range(35)},
    }
    warnings_list = [{"message": f"Warning evidence {index}: 保留所有校准限制"} for index in range(10)]
    path = export_static_report_pptx(
        tmp_path / "long.pptx", title=manifest["project_name"], manifest=manifest,
        artifacts={}, warnings=warnings_list, package_root=tmp_path,
    )
    presentation = Presentation(path)
    summary_slides = [slide for slide in presentation.slides
                      if any(shape.has_text_frame and shape.text.startswith("Summary")
                             for shape in slide.shapes)]
    assert len(summary_slides) >= 3
    text = "".join(shape.text.replace("\n", "") for slide in summary_slides
                   for shape in slide.shapes if shape.has_text_frame)
    for key, value in manifest.items():
        assert f"{key}: {value}" in text
    for warning in warnings_list:
        assert warning["message"] in text
    for slide in summary_slides:
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0
            assert shape.left + shape.width <= presentation.slide_width
            assert shape.top + shape.height <= presentation.slide_height


def test_pptx_contains_portrait_landscape_and_long_caption_figures(tmp_path):
    from PIL import Image
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    Image.new("RGB", (200, 900), "blue").save(tmp_path / "portrait.png")
    Image.new("RGB", (1200, 150), "green").save(tmp_path / "landscape.png")
    path = export_static_report_pptx(
        tmp_path / "figures.pptx", title="demo", manifest={},
        artifacts={"tic": "portrait.png", "ion_volume_renders": [
            {"ion_label": "71Ga+", "mass": 70.92463418745673, "path": "landscape.png"}
        ]}, warnings=[], package_root=tmp_path,
    )
    presentation = Presentation(path)
    pictures = []
    for slide in presentation.slides:
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0
            assert shape.left + shape.width <= presentation.slide_width
            assert shape.top + shape.height <= presentation.slide_height
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                pictures.append(shape)
                for text_shape in slide.shapes:
                    if text_shape.has_text_frame:
                        assert text_shape.top + text_shape.height <= shape.top
                image_width, image_height = shape.image.size
                assert abs(shape.width / shape.height - image_width / image_height) < 1e-5
    assert len(pictures) == 2


def test_pdf_wraps_and_paginates_all_manifest_and_warning_evidence(tmp_path, monkeypatch):
    from matplotlib.backends.backend_pdf import PdfPages

    manifest = {
        "input_files": "E:/" + "完整的中文测量来源目录/" * 25 + "sample.raw",
        **{f"reference_{index}": f"measured_mass_{index}" for index in range(55)},
    }
    report_warnings = [f"Calibration uncertainty evidence {index}" for index in range(12)]
    rendered_text = []
    original_savefig = PdfPages.savefig

    def observe_page(pdf, figure=None, **kwargs):
        figure.canvas.draw()
        for text in figure.texts:
            bounds = text.get_window_extent(figure.canvas.get_renderer())
            assert bounds.x0 >= 0 and bounds.y0 >= 0
            assert bounds.x1 <= figure.bbox.width and bounds.y1 <= figure.bbox.height
            rendered_text.append(text.get_text())
        return original_savefig(pdf, figure, **kwargs)

    monkeypatch.setattr(PdfPages, "savefig", observe_page)
    result = export_static_report_pdf(
        tmp_path / "long.pdf", title="完整中文报告", manifest=manifest,
        warnings=report_warnings, artifacts={}, package_root=tmp_path,
    )
    assert result.read_bytes().startswith(b"%PDF")
    assert len(rendered_text) >= 2
    joined = "".join(rendered_text).replace("\n", "")
    for key, value in manifest.items():
        assert f"{key}: {value}" in joined
    assert all(warning in joined for warning in report_warnings)


def test_pdf_long_ion_caption_fits_page_and_preserves_all_text(tmp_path, monkeypatch):
    from PIL import Image
    from matplotlib.backends.backend_pdf import PdfPages

    Image.new("RGB", (120, 80), "blue").save(tmp_path / "volume.png")
    label = "imported-ion-evidence/完整离子来源-" * 100
    caption = f"3D Ion Volume {label} m/z 71.0"
    rendered_text, images = [], []
    original_savefig = PdfPages.savefig

    def observe_page(pdf, figure=None, **kwargs):
        figure.canvas.draw()
        for text in figure.texts:
            bounds = text.get_window_extent(figure.canvas.get_renderer())
            assert bounds.x0 >= 0 and bounds.y0 >= 0
            assert bounds.x1 <= figure.bbox.width and bounds.y1 <= figure.bbox.height
            rendered_text.append(text.get_text())
        for ax in figure.axes:
            images.extend(ax.images)
            assert all(ax.bbox.extents >= 0)
            assert ax.bbox.x1 <= figure.bbox.width and ax.bbox.y1 <= figure.bbox.height
        return original_savefig(pdf, figure, **kwargs)

    monkeypatch.setattr(PdfPages, "savefig", observe_page)
    result = export_static_report_pdf(
        tmp_path / "caption.pdf", title="Volume evidence", manifest={}, warnings=[],
        artifacts={"ion_volume_renders": [{"ion_label": label, "mass": 71.0, "path": "volume.png"}]},
        package_root=tmp_path,
    )
    assert result.read_bytes().startswith(b"%PDF")
    assert caption in "".join(rendered_text).replace("\n", "")
    assert len(images) == 1


@pytest.mark.parametrize("label", ["完整离子来源与样品层结构" * 70, "imported-ion-source-" * 70],
                         ids=["long-cjk", "long-latin"])
@pytest.mark.parametrize("report_format", ["pdf", "pptx"])
def test_paginated_figure_retains_identity_and_complete_preceding_caption(
    tmp_path, monkeypatch, label, report_format,
):
    """Copying a figure page must retain its identity after a long evidence caption."""
    from copy import deepcopy
    from PIL import Image
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextToPath
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    image_path = tmp_path / "volume.png"
    Image.new("RGB", (120, 80), "blue").save(image_path)
    image_bytes = image_path.read_bytes()
    artifacts = {"ion_volume_renders": [{
        "ion_label": label, "mass": 71.0, "path": "volume.png",
        "cycles_sampled": 80, "cycles_total": 410, "total_counts": 12345,
        "render": "volume projections and slices",
        "integration": {"display_window": [70.75, 71.25],
                        "window_source": "fallback_tolerance",
                        "method": "inclusive_raw_event_mass_bounds"},
    }]}
    original_artifacts = deepcopy(artifacts)
    full_caption = (
        f"3D Ion Volume {label} m/z 71.0; 80/410 sampled cycles; "
        "displayed window [70.75, 71.25] amu; fallback tolerance window; "
        "sampled counts 12345; volume projections and slices; exact RAW-event window"
    )
    pages = []
    if report_format == "pdf":
        original_savefig = PdfPages.savefig

        def observe_page(pdf, figure=None, **kwargs):
            figure.canvas.draw()
            bounds = [text.get_window_extent(figure.canvas.get_renderer())
                      for text in figure.texts]
            for box in bounds:
                assert box.x0 >= 0 and box.y0 >= 0
                assert box.x1 <= figure.bbox.width and box.y1 <= figure.bbox.height
            image_axes = [ax for ax in figure.axes if ax.images]
            if image_axes:
                assert bounds
                assert min(box.y0 for box in bounds) >= max(ax.bbox.y1 for ax in image_axes)
            pages.append({"text": [text.get_text() for text in figure.texts],
                          "pictures": len(image_axes)})
            return original_savefig(pdf, figure, **kwargs)

        monkeypatch.setattr(PdfPages, "savefig", observe_page)
        export_static_report_pdf(
            tmp_path / "identity.pdf", title="Evidence", manifest={}, artifacts=artifacts,
            warnings=[], package_root=tmp_path,
        )
    else:
        path = export_static_report_pptx(
            tmp_path / "identity.pptx", title="Evidence", manifest={}, artifacts=artifacts,
            warnings=[], package_root=tmp_path,
        )
        presentation = Presentation(path)
        measure = TextToPath()
        for slide in presentation.slides:
            pictures = [shape for shape in slide.shapes
                        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
            text_shapes = [shape for shape in slide.shapes if shape.has_text_frame]
            for shape in slide.shapes:
                assert shape.left >= 0 and shape.top >= 0
                assert shape.left + shape.width <= presentation.slide_width
                assert shape.top + shape.height <= presentation.slide_height
            for picture in pictures:
                assert picture.image.blob == image_bytes
                assert text_shapes
                assert max(shape.top + shape.height for shape in text_shapes) <= picture.top
            for shape in text_shapes:
                for paragraph in shape.text_frame.paragraphs:
                    # An empty summary box has an unstyled empty paragraph.
                    # Measure every rendered line; there are no glyphs in it.
                    if not paragraph.text:
                        continue
                    assert paragraph.font.size is not None
                    properties = FontProperties(family=paragraph.font.name,
                                                size=paragraph.font.size.pt)
                    text_width = measure.get_text_width_height_descent(
                        paragraph.text, properties, False,
                    )[0]
                    assert text_width <= shape.width / 12700
            pages.append({"text": [shape.text for shape in text_shapes],
                          "pictures": len(pictures)})

    picture_indices = [index for index, page in enumerate(pages) if page["pictures"]]
    assert len(picture_indices) == 1
    picture_index = picture_indices[0]
    preceding_text = "".join(text for page in pages[:picture_index] for text in page["text"])
    assert full_caption in preceding_text.replace("\n", "")
    identity_lines = "\n".join(pages[picture_index]["text"]).splitlines()
    assert 1 <= len(identity_lines) <= 2
    identity = "".join(identity_lines)
    assert identity.startswith(f"3D Ion Volume {label[:8]}")
    assert "..." in identity and "full caption on preceding pages" in identity
    assert artifacts == original_artifacts
    assert image_path.read_bytes() == image_bytes


@pytest.mark.parametrize("report_format", ["pdf", "pptx"])
def test_short_figure_caption_stays_on_image_page_unchanged(tmp_path, monkeypatch, report_format):
    from PIL import Image
    from matplotlib.backends.backend_pdf import PdfPages
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    Image.new("RGB", (120, 80), "blue").save(tmp_path / "tic.png")
    image_page_text = []
    if report_format == "pdf":
        original_savefig = PdfPages.savefig

        def observe_page(pdf, figure=None, **kwargs):
            if any(ax.images for ax in figure.axes):
                image_page_text.append([text.get_text() for text in figure.texts])
            return original_savefig(pdf, figure, **kwargs)

        monkeypatch.setattr(PdfPages, "savefig", observe_page)
        export_static_report_pdf(
            tmp_path / "short.pdf", title="Evidence", manifest={},
            artifacts={"tic": "tic.png"}, warnings=[], package_root=tmp_path,
        )
    else:
        path = export_static_report_pptx(
            tmp_path / "short.pptx", title="Evidence", manifest={},
            artifacts={"tic": "tic.png"}, warnings=[], package_root=tmp_path,
        )
        for slide in Presentation(path).slides:
            if any(shape.shape_type == MSO_SHAPE_TYPE.PICTURE for shape in slide.shapes):
                image_page_text.append([shape.text for shape in slide.shapes if shape.has_text_frame])
    assert image_page_text == [["TIC"]]
