from pathlib import Path
import json
import shutil

from psi_export_rebuilder.packaging.finalize import cleanup_hades_tree, compress_hades_tree, decompress_hades_tree
from psi_export_rebuilder.dedup.run import dedup_tree
from psi_export_rebuilder.dedup.restore import restore_dedup_tree
from psi_export_rebuilder.backup.regen_tree import regen_backup_from_tree


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_small_tree(tmp_path: Path) -> Path:
    root = tmp_path / "USER_EXPORT"
    _write(root / "FC1" / "Measurement" / "file.bin", "abc")
    _write(root / "FC1" / "Analysis" / "ParametersImages" / "a.png", "x")
    _write(root / "FC1" / "Analysis" / "Fc_Plant.csv", "h1,h2\n1,2\n")
    _write(root / "ROOT1" / "Measurement" / "sample_Original.tif", "orig")
    _write(root / "ROOT1" / "Measurement" / "sample_FishEyeCorrected.tif", "fish")
    _write(root / "ROOT1" / "Measurement" / "sample_Original.png", "png")
    _write(root / "ROOT1" / "Analysis" / "maskdir" / "mask.png", "m")
    _write(root / "TrayProfiles" / "p.csv", "Position,Plant ID\nA1,P1\n")
    _write(root / "123_ActionProtocol.txt", "go")
    _write(root / "Seed_2025-01-01_10-00-00_Plant-A1_Side-0.jpg", "jpg")
    return root


def test_cleanup_and_compress_without_chunking(tmp_path: Path):
    root = _make_small_tree(tmp_path)
    cleanup_hades_tree(root, tif_chunk=False)
    meas = root / "ROOT1" / "Measurement"
    kept = sorted(p.name for p in meas.rglob('*') if p.is_file())
    assert kept == ["sample_Original.tif"]

    compress_hades_tree(root, zstd_level=3)
    assert (root / "FC1" / "Measurement.tar.zst").exists()
    assert (root / "ROOT1" / "Measurement.tar.zst").exists()
    assert (root / "FC1" / "Analysis" / "ParametersImages.tar.zst").exists()
    assert (root / "ROOT1" / "Analysis" / "maskdir.tar.zst").exists()
    assert (root / "ActionProtocols.tar.zst").exists()
    assert (root / "SeedImages.tar.zst").exists()
    assert not (root / "FC1" / "Measurement").exists()
    assert not (root / "123_ActionProtocol.txt").exists()

    decompress_hades_tree(root, remove_archives=False)
    assert (root / "FC1" / "Measurement" / "file.bin").exists()
    assert (root / "ROOT1" / "Measurement" / "sample_Original.tif").exists()
    assert (root / "123_ActionProtocol.txt").exists()


def test_dedup_restore_and_regen_from_tree(tmp_path: Path):
    source = tmp_path / "src"
    _write(source / "a.txt", "same")
    _write(source / "b.txt", "same")
    _write(source / "sub" / "c.txt", "other")
    _write(source / "sub" / "d.txt", "same")

    manifest = tmp_path / "reports" / "dedup"
    dedup_tree(source, manifest, keep_k=1)
    product = tmp_path / "product"
    shutil.copytree(source, product / "data")
    shutil.copytree(manifest, product / "reports" / "dedup", dirs_exist_ok=True)

    restored = tmp_path / "restored"
    rep = restore_dedup_tree(dedup_root=product, restore_root=restored, mode="copy")
    assert rep.exists()
    assert (restored / "a.txt").read_text(encoding="utf-8") == "same"
    assert (restored / "b.txt").read_text(encoding="utf-8") == "same"
    assert (restored / "sub" / "d.txt").read_text(encoding="utf-8") == "same"

    original_backup = tmp_path / "orig_backup"
    _write(original_backup / "convertReport.xml", "<ConvertReport><FileConvertTable FileNumber=\"2\"><File local=\"f1.bin\" /><File local=\"f2.bin\" /></FileConvertTable></ConvertReport>")
    mapping_json = tmp_path / "mapping.json"
    mapping_json.write_text(json.dumps({"entries": [{"backup_name": "f1.bin", "user_rel": "b.txt"}, {"backup_name": "f2.bin", "user_rel": "sub/c.txt"}]}), encoding="utf-8")

    out_backup = tmp_path / "regen"
    regen_report = regen_backup_from_tree(
        original_backup_root=original_backup,
        source_tree_root=product / "data",
        mapping_json=mapping_json,
        out_backup_root=out_backup,
        link_mode="copy",
        dedup_manifest_dir=product / "reports" / "dedup",
    )
    assert regen_report.exists()
    assert (out_backup / "BackupedFiles" / "f1.bin").read_text(encoding="utf-8") == "same"
    assert (out_backup / "BackupedFiles" / "f2.bin").read_text(encoding="utf-8") == "other"
