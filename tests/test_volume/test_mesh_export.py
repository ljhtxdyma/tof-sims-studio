"""Tests for iso-surface mesh extraction + export (the official 3DM equivalent)."""
import numpy as np
import pytest

from tof_sims_studio.core.volume import iso_surface_mesh, write_mesh_ply


def _blob():
    vol = np.zeros((8, 8, 8), dtype=float)
    vol[2:6, 2:6, 2:6] = 10.0
    return vol


class TestIsoSurfaceMesh:
    def test_extracts_triangle_mesh(self):
        verts, faces = iso_surface_mesh(_blob(), threshold=5.0)
        assert verts.ndim == 2 and verts.shape[1] == 3
        assert faces.ndim == 2 and faces.shape[1] == 3
        assert len(verts) > 0 and len(faces) > 0

    def test_threshold_outside_range_raises(self):
        with pytest.raises(ValueError):
            iso_surface_mesh(_blob(), threshold=999.0)


class TestWriteMeshPly:
    def test_writes_valid_ply(self, tmp_path):
        verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        faces = np.array([[0, 1, 2]])
        out = tmp_path / "mesh.ply"
        write_mesh_ply(verts, faces, out)
        text = out.read_text(encoding="utf-8")
        assert text.startswith("ply")
        assert "element vertex 3" in text
        assert "element face 1" in text
        assert "3 0 1 2" in text  # one triangle face referencing the 3 vertices

    def test_roundtrip_from_extracted_mesh(self, tmp_path):
        verts, faces = iso_surface_mesh(_blob(), threshold=5.0)
        out = tmp_path / "iso.ply"
        write_mesh_ply(verts, faces, out)
        text = out.read_text(encoding="utf-8")
        assert f"element vertex {len(verts)}" in text
        assert f"element face {len(faces)}" in text
