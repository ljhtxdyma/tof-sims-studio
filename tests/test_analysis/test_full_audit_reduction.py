"""Reject scientifically empty reduction inputs before native numerical code."""
from pathlib import Path
import subprocess
import sys
import warnings

import numpy as np
import pytest

from tof_sims_studio.core.analysis.pca import run_pca
from tof_sims_studio.core.analysis.reduction import run_tsne, run_umap
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset


def _dataset(cube):
    metadata = DatasetMetadata("synthetic.raw", "test", "Positive", 1.0,
                               cube.shape[1:3], (1., 10.), 1, False, {})
    return SpectrumDataset(metadata, np.arange(cube.shape[-1], dtype=float), cube)


@pytest.mark.parametrize("fill", [0., 1., 100.])
@pytest.mark.parametrize("poisson", [False, True])
def test_pca_constant_spectra_raise_clear_error_instead_of_nan_variance(fill, poisson):
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(ValueError, match="variation"):
            run_pca(_dataset(np.full((1, 3, 4, 5), fill)), n_components=2, poisson_scale=poisson)


@pytest.mark.parametrize("method", [run_pca, run_tsne, run_umap])
@pytest.mark.parametrize("bad", [np.nan, np.inf])
def test_reductions_reject_nonfinite_input_before_algorithms(method, bad):
    if method is run_umap:
        pytest.importorskip("umap")
    cube = np.arange(60, dtype=float).reshape(1, 3, 4, 5)
    cube[0, 0, 0, 0] = bad
    with pytest.raises(ValueError, match="finite"):
        method(_dataset(cube), n_components=2)


def test_poisson_pca_does_not_silently_treat_negative_difference_spectra_as_counts():
    cube = np.arange(60, dtype=float).reshape(1, 3, 4, 5) - 20
    with pytest.raises(ValueError, match="nonnegative"):
        run_pca(_dataset(cube), n_components=2)
    assert np.isfinite(run_pca(_dataset(cube), n_components=2, poisson_scale=False).scores).all()


@pytest.mark.parametrize("kind", ["ones", "zeros", "dose_only"])
def test_tsne_degenerate_data_cannot_terminate_the_python_interpreter(kind):
    code = f"""
import numpy as np
from tof_sims_studio.core.analysis.reduction import run_tsne
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
cube = np.ones((1,3,4,5))
if {kind!r} == 'zeros': cube[:] = 0
if {kind!r} == 'dose_only': cube *= np.arange(1,13).reshape(1,3,4,1)
metadata = DatasetMetadata('synthetic.raw','test','Positive',1,(3,4),(1,10),1,False,{{}})
try:
    run_tsne(SpectrumDataset(metadata,np.arange(5.),cube))
except ValueError as exc:
    assert 'composition' in str(exc)
    print('controlled_error')
else:
    raise AssertionError('a degenerate composition must not yield an embedding')
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            cwd=Path(__file__).resolve().parents[2], timeout=20)
    assert result.returncode == 0, result.stderr
    assert "controlled_error" in result.stdout


def test_umap_rejects_constant_composition():
    pytest.importorskip("umap")
    with pytest.raises(ValueError, match="composition"):
        run_umap(_dataset(np.ones((1, 3, 4, 5))))


@pytest.mark.parametrize("method", [run_tsne, run_umap])
def test_proportional_decimal_spectra_are_not_grouped_by_roundoff(method):
    if method is run_umap:
        pytest.importorskip("umap")
    cube = (np.array([.1, .2, .3, .7, 1.1])[None, :] * np.arange(1, 13)[:, None]).reshape(1, 3, 4, 5)
    with pytest.raises(ValueError, match="composition"):
        method(_dataset(cube))


def test_roundoff_guard_preserves_resolvable_low_abundance_composition():
    from tof_sims_studio.core.analysis.reduction import _tic_normalize, _validate_embedding_data

    data = np.tile([1., 1e-30], (12, 1))
    data[:, 1] *= np.linspace(1., 1.01, 12)
    normalized = _tic_normalize(data)

    _validate_embedding_data(normalized, "test")
    # The guard must accept this data on its own merits: every row stays on the
    # unit scale and the low-abundance channel keeps its relative spread rather
    # than being clamped away by the roundoff comparison.
    np.testing.assert_allclose(normalized.sum(axis=1), 1.0)
    assert np.ptp(normalized[:, 1]) > 0


def test_mcr_reconstructs_a_known_nonnegative_two_component_mixture():
    from tof_sims_studio.core.analysis.mcr import run_mcr

    spectra = np.array([[8., 4., 0., 0., 1., 0.], [0., 0., 6., 3., 0., 2.]])
    proportion = np.linspace(0, 1, 24)
    concentrations = np.column_stack([proportion, 1 - proportion])
    data = concentrations @ spectra
    result = run_mcr(_dataset(data.reshape(1, 4, 6, 6)), n_components=2)
    recovered = result.concentrations.reshape(24, 2) @ result.spectra
    assert np.linalg.norm(recovered - data) / np.linalg.norm(data) < .01
    assert result.concentrations.min() >= 0
    assert result.spectra.min() >= 0
