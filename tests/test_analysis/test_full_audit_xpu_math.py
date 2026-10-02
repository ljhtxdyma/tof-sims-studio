"""Exercise XPU numerical code with CPU Torch, without claiming device coverage."""
import numpy as np
import pytest
from sklearn.decomposition import PCA

from tof_sims_studio.core.analysis import xpu_backend


@pytest.fixture
def torch_cpu(monkeypatch):
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(xpu_backend, "_to_xpu", lambda data: torch.as_tensor(data, dtype=torch.float32))
    return torch


def test_truncated_xpu_pca_variance_uses_all_singular_values(torch_cpu):
    data = np.random.default_rng(24).normal(size=(40, 8))
    scores, loadings, explained = xpu_backend.xpu_pca(data, 2)
    reference = PCA(n_components=2).fit(data)
    np.testing.assert_allclose(explained, reference.explained_variance_ratio_, rtol=2e-5)
    assert float(explained.sum()) < 0.8
    # SVD signs are arbitrary; reconstruct the centered rank-two projection.
    np.testing.assert_allclose(scores @ loadings, reference.transform(data) @ reference.components_,
                               atol=2e-5)


def test_xpu_kmeans_inertia_is_sum_of_squared_distances(torch_cpu):
    data = np.array([[0., 0.], [1., 0.], [3., 0.], [10., 0.], [13., 0.], [18., 0.]])
    labels, centers, inertia = xpu_backend.xpu_kmeans(data, 2, n_init=3)
    assigned = centers[labels.astype(int)]
    expected = float(np.square(data - assigned).sum())
    assert inertia == pytest.approx(expected, rel=1e-6)
    assert np.issubdtype(labels.dtype, np.integer)


def test_xpu_kmeans_identical_spectra_have_finite_zero_inertia(torch_cpu):
    data = np.ones((12, 4))
    labels, centers, inertia = xpu_backend.xpu_kmeans(data, 3, n_init=2)
    assert np.isfinite(centers).all()
    assert np.isfinite(labels).all()
    assert inertia == 0
    np.testing.assert_array_equal(centers, np.ones((3, 4)))


def test_xpu_kmeans_fewer_unique_spectra_than_clusters_is_supported(torch_cpu):
    data = np.repeat([[0., 0.], [4., 5.]], 5, axis=0)
    labels, centers, inertia = xpu_backend.xpu_kmeans(data, 4, n_init=2)
    assert inertia == 0
    np.testing.assert_array_equal(centers[labels.astype(int)], data)


def test_xpu_kmeans_repeats_seed_without_changing_global_torch_rng(torch_cpu):
    data = np.random.default_rng(8).normal(size=(20, 4))
    torch_cpu.manual_seed(983)
    state = torch_cpu.random.get_rng_state().clone()
    first = xpu_backend.xpu_kmeans(data, 3, n_init=2, random_state=31)
    assert torch_cpu.equal(state, torch_cpu.random.get_rng_state())
    second = xpu_backend.xpu_kmeans(data, 3, n_init=2, random_state=31)
    np.testing.assert_array_equal(first[0], second[0])
    np.testing.assert_array_equal(first[1], second[1])
    assert first[2] == second[2]
