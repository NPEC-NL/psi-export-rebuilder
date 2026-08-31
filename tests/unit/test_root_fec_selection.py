from pathlib import Path

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.packaging.finalize import _cleanup_root_measurement_dir
from psi_export_rebuilder.transforms.tif_chunk import is_target_tif


def test_root_measurement_prefers_original_over_fec(tmp_path: Path):
    root = tmp_path
    m = root / "ROOT1" / "Measurement"
    m.mkdir(parents=True)
    orig = m / "123_ROOT1_Original.tif"
    fec = m / "123_ROOT1_FishEyeCorrected.tif"
    orig.write_bytes(b"a")
    fec.write_bytes(b"b")

    adapter = HadesAdapter(root)
    files = adapter.sensor_measurement_files("ROOT1")
    assert files == [orig]


def test_root_measurement_falls_back_to_fec(tmp_path: Path):
    root = tmp_path
    m = root / "ROOT2" / "Measurement"
    m.mkdir(parents=True)
    fec = m / "123_ROOT2_FishEyeCorrected.tif"
    fec.write_bytes(b"b")

    adapter = HadesAdapter(root)
    files = adapter.sensor_measurement_files("ROOT2")
    assert files == [fec]


def test_is_target_tif_falls_back_to_fec_when_original_missing(tmp_path: Path):
    fec = tmp_path / "x_FishEyeCorrected.tif"
    fec.write_bytes(b"x")
    assert is_target_tif(fec) is True
    orig = tmp_path / "x_Original.tif"
    orig.write_bytes(b"y")
    assert is_target_tif(fec) is False


def test_cleanup_keeps_fec_when_original_missing(tmp_path: Path):
    m = tmp_path / "ROOT1" / "Measurement"
    m.mkdir(parents=True)
    fec = m / "x_FishEyeCorrected.tif"
    png = m / "x_FishEyeCorrected.png"
    fec.write_bytes(b"x")
    png.write_bytes(b"p")

    rep = _cleanup_root_measurement_dir(m, tif_chunk=False, verbose=0)
    assert fec.exists()
    assert not png.exists()
    assert rep["saved_bytes"] >= 0
