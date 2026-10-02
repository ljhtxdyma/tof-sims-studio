import sqlite3

import pytest

from tof_sims_studio.core.annotation import isotopes, tofdr_fragments, tofdr_learning
from tof_sims_studio.core.annotation import tofdr_paths as paths
from tof_sims_studio.core.annotation import tofdr_reference


_ASSET_PARTS = ("Learning", "SupportFiles", "priority.dat")


@pytest.fixture(autouse=True)
def _clear_asset_caches():
    _clear_all_caches()
    yield
    _clear_all_caches()


def test_resolver_uses_documented_precedence_and_accepts_database_home(
    tmp_path,
    monkeypatch,
):
    env_primary = tmp_path / "primary" / "Database"
    env_alias_root = tmp_path / "alias"
    repository = tmp_path / "repository" / "Database"
    windows = tmp_path / "windows" / "Database"
    packaged_root = tmp_path / "package"

    for database, value in (
        (env_primary, "primary"),
        (env_alias_root / "Database", "alias"),
        (repository, "repository"),
        (windows, "windows"),
    ):
        _write(database.joinpath(*_ASSET_PARTS), value)
    _write(packaged_root / "resources" / "tofdr" / "priority.dat", "packaged")

    monkeypatch.setenv("TOF_DR_HOME", str(env_primary))
    monkeypatch.setenv("TOFDR_HOME", str(env_alias_root))
    monkeypatch.setattr(paths, "_REPO_DATABASE_DIR", repository)
    monkeypatch.setattr(paths, "_WINDOWS_DATABASE_DIR", windows)
    monkeypatch.setattr(paths.resources, "files", lambda _package: packaged_root)

    location = paths.locate_tofdr_asset(
        *_ASSET_PARTS,
        packaged_parts=("priority.dat",),
    )

    assert paths.TOFDR_PATH_PRECEDENCE == (
        "TOF_DR_HOME",
        "TOFDR_HOME",
        "repository",
        "windows_install",
        "packaged",
    )
    assert location is not None
    assert location.path == env_primary.joinpath(*_ASSET_PARTS)
    assert location.source == "environment:TOF_DR_HOME"


def test_resolver_falls_through_partial_database_and_packaged_last(tmp_path, monkeypatch):
    repository = tmp_path / "repository" / "Database"
    windows = tmp_path / "windows" / "Database"
    packaged_root = tmp_path / "package"
    repository.mkdir(parents=True)
    windows_asset = windows.joinpath(*_ASSET_PARTS)
    _write(windows_asset, "windows")
    packaged_asset = packaged_root / "resources" / "tofdr" / "priority.dat"
    _write(packaged_asset, "packaged")

    monkeypatch.delenv("TOF_DR_HOME", raising=False)
    monkeypatch.delenv("TOFDR_HOME", raising=False)
    monkeypatch.setattr(paths, "_REPO_DATABASE_DIR", repository)
    monkeypatch.setattr(paths, "_WINDOWS_DATABASE_DIR", windows)
    monkeypatch.setattr(paths.resources, "files", lambda _package: packaged_root)

    location = paths.locate_tofdr_asset(
        *_ASSET_PARTS,
        packaged_parts=("priority.dat",),
    )
    assert location == paths.TofDrAssetLocation(windows_asset, "windows_install")

    windows_asset.unlink()
    paths.clear_tofdr_path_caches()
    location = paths.locate_tofdr_asset(
        *_ASSET_PARTS,
        packaged_parts=("priority.dat",),
    )
    assert location == paths.TofDrAssetLocation(packaged_asset, "packaged")


def test_resolver_cache_observes_environment_changes(tmp_path, monkeypatch):
    repository = tmp_path / "repository" / "Database"
    environment_root = tmp_path / "configured"
    repository_asset = repository.joinpath(*_ASSET_PARTS)
    environment_asset = environment_root.joinpath("Database", *_ASSET_PARTS)
    _write(repository_asset, "repository")
    _write(environment_asset, "environment")

    monkeypatch.delenv("TOF_DR_HOME", raising=False)
    monkeypatch.delenv("TOFDR_HOME", raising=False)
    monkeypatch.setattr(paths, "_REPO_DATABASE_DIR", repository)
    monkeypatch.setattr(paths, "_WINDOWS_DATABASE_DIR", tmp_path / "missing")

    first = paths.locate_tofdr_asset(*_ASSET_PARTS)
    monkeypatch.setenv("TOF_DR_HOME", str(environment_root))
    second = paths.locate_tofdr_asset(*_ASSET_PARTS)

    assert first == paths.TofDrAssetLocation(repository_asset, "repository")
    assert second == paths.TofDrAssetLocation(
        environment_asset,
        "environment:TOF_DR_HOME",
    )


def test_all_tofdr_annotation_loaders_use_shared_environment_database(tmp_path, monkeypatch):
    installation_root = tmp_path / "tof-dr"
    database = installation_root / "Database"
    support = database / "Learning" / "SupportFiles"
    _write(support / "ML_FragmentTable.csv", "42.0,Env,Env,Env,1\n")
    _write(support / "ML_NPZ_Ranges.csv", ',ranges\n0,"(1.0, 2.0)"\n')
    _write(
        support / "model#0.txt",
        "objective=binary sigmoid:1\n"
        "max_feature_idx=0\n"
        "feature_names=f0\n"
        "Tree=0\n"
        "split_feature=0\n",
    )
    _write_reference_spectrum(database)
    _write_isotope_database(database / "TraceMetals" / "TraceMetalsElements.sqlite")

    monkeypatch.setenv("TOF_DR_HOME", str(installation_root))
    monkeypatch.delenv("TOFDR_HOME", raising=False)
    monkeypatch.setattr(paths, "_REPO_DATABASE_DIR", tmp_path / "missing-repository")
    monkeypatch.setattr(paths, "_WINDOWS_DATABASE_DIR", tmp_path / "missing-windows")
    _clear_all_caches()

    fragments = tofdr_fragments.load_tofdr_fragment_table()
    windows = tofdr_learning.load_mass_feature_windows()
    models = tofdr_learning.load_model_inventory()
    isotope_table = isotopes.load_isotope_table()
    spectra = tofdr_reference.load_reference_library_index()

    assert [fragment.formula for fragment in fragments] == ["Env"]
    assert [(window.low_mass, window.high_mass) for window in windows] == [(1.0, 2.0)]
    assert [model.name for model in models] == ["model#0.txt"]
    assert [record.mass for record in isotope_table["Ga"]] == [68.9255735, 70.92470258]
    assert isotopes.isotope_table_source() == "local_tofdr_trace_metals_sqlite"
    assert [entry.identifier for entry in spectra] == ["ENV001"]
    assert spectra[0].has_structure is True


def test_resolver_rejects_parent_traversal():
    with pytest.raises(ValueError, match="must be relative"):
        paths.locate_tofdr_asset("..", "Database")


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_reference_spectrum(database):
    _write(
        database / "CdbSpectra" / "ENV001.cas",
        "\n".join(
            (
                "SOFH",
                "Technique: +ToFSIMS",
                "FileType: SPECTRUM",
                "AcqFilename: ENV001",
                "Comment: Environment library",
                "Calibrated: yes",
                "DataType: ASCII",
                "SpectralRegDef: 0 Total 3 0.0 2.0 0.0 4.0",
                "EOFH",
                "3 1 2 3",
            )
        ),
    )
    structure = database / "Structures" / "ENV001.wmf"
    structure.parent.mkdir(parents=True, exist_ok=True)
    structure.write_bytes(b"wmf")


def _write_isotope_database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE Elements (AtomicNumber INTEGER, Symbol TEXT)")
        connection.execute(
            "CREATE TABLE Isotopes (ElementID INTEGER, Mass REAL, Abundance REAL)"
        )
        connection.execute("INSERT INTO Elements VALUES (31, 'Ga')")
        connection.executemany(
            "INSERT INTO Isotopes VALUES (31, ?, ?)",
            ((68.9255735, 0.60108), (70.92470258, 0.39892)),
        )


def _clear_all_caches():
    paths.clear_tofdr_path_caches()
    tofdr_fragments.load_tofdr_fragment_table.cache_clear()
    tofdr_fragments._tofdr_fragment_masses.cache_clear()
    tofdr_learning.load_mass_feature_windows.cache_clear()
    tofdr_learning.load_model_inventory.cache_clear()
    isotopes.load_isotope_table.cache_clear()
    isotopes._cached_isotope_markers.cache_clear()
    tofdr_reference._cached_reference_library_index.cache_clear()
    tofdr_reference._reference_top_peaks.cache_clear()
