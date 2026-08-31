from pathlib import Path
import json

from psi_export_rebuilder.indexing.index_manifest import build_hades_manifest
from psi_export_rebuilder.packaging.finalize import cleanup_hades_tree, compress_hades_tree


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_compressible_tree(tmp_path: Path) -> Path:
    root = tmp_path / "USER_EXPORT"
    _write(root / "FC1" / "Measurement" / "file.bin", "abc")
    _write(root / "FC1" / "Analysis" / "ParameterImages" / "a.png", "x")
    _write(root / "ROOT1" / "Measurement" / "sample_Original.tif", "orig")
    _write(root / "ROOT1" / "Analysis" / "maskdir" / "mask.png", "m")
    _write(root / "TrayProfiles" / "p.csv", "Position,Plant ID\nA1,P1\n")
    return root


def test_manifest_indexes_sensor_archives_after_compression(tmp_path):
    root = _make_compressible_tree(tmp_path)
    cleanup_hades_tree(root, tif_chunk=False)
    compress_hades_tree(root, zstd_level=3)

    paths = build_hades_manifest(root, tmp_path / "index")
    rels = {
        json.loads(line)["rel_path"]
        for line in paths["manifest"].read_text(encoding="utf-8").splitlines()
        if line.strip()
    }

    assert "FC1/Measurement.tar.zst" in rels
    assert "ROOT1/Measurement.tar.zst" in rels
    assert "FC1/Analysis/ParameterImages.tar.zst" in rels
    assert "ROOT1/Analysis/maskdir.tar.zst" in rels
