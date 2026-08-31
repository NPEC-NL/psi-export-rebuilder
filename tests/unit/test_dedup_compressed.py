from pathlib import Path
import json
import shutil

from psi_export_rebuilder.dedup.run import dedup_tree
from psi_export_rebuilder.dedup.restore import restore_dedup_tree
from psi_export_rebuilder.backup.regen import regen_backup_from_dedup


def test_dedup_in_place_restore_and_regen(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("hello world\n", encoding="utf-8")
    (src / "b.txt").write_text("hello world\n", encoding="utf-8")
    (src / "c.txt").write_text("hello world\n", encoding="utf-8")
    (src / "d.txt").write_text("different\n", encoding="utf-8")

    manifest = tmp_path / "reports" / "dedup"
    out = dedup_tree(src, manifest, compression="none", keep_k=2)
    rep = json.loads(out["dedup_report"].read_text(encoding="utf-8"))
    assert rep["compression"] == "none"
    assert rep["removed_duplicate_count"] == 1
    assert (src / "a.txt").exists()
    assert (src / "b.txt").exists()
    assert not (src / "c.txt").exists()

    product = tmp_path / "product"
    shutil.copytree(src, product / "data")
    shutil.copytree(manifest, product / "reports" / "dedup", dirs_exist_ok=True)

    restored = tmp_path / "restored"
    rep_path = restore_dedup_tree(dedup_root=product, restore_root=restored, mode="auto")
    assert rep_path.exists()
    assert (restored / "a.txt").read_text(encoding="utf-8") == "hello world\n"
    assert (restored / "b.txt").read_text(encoding="utf-8") == "hello world\n"
    assert (restored / "c.txt").read_text(encoding="utf-8") == "hello world\n"
    assert (restored / "d.txt").read_text(encoding="utf-8") == "different\n"

    original_backup = tmp_path / "orig_backup"
    bf = original_backup / "BackupedFiles"
    bf.mkdir(parents=True)
    (bf / "alpha.bin").write_text("hello world\n", encoding="utf-8")
    convert = original_backup / "convertReport.xml"
    convert.write_text("<root><FileConvertTable FileNumber=\"1\"><File local=\"alpha.bin\" /></FileConvertTable></root>", encoding="utf-8")
    mapping_json = tmp_path / "mapping.json"
    mapping_json.write_text(json.dumps({"entries": [{"backup_name": "alpha.bin", "user_rel": "c.txt"}]}), encoding="utf-8")

    out_backup = tmp_path / "regen"
    regen_report = regen_backup_from_dedup(
        original_backup_root=original_backup,
        dedup_root=product,
        mapping_json=mapping_json,
        out_backup_root=out_backup,
    )
    assert regen_report.exists()
    assert (out_backup / "BackupedFiles" / "alpha.bin").read_text(encoding="utf-8") == "hello world\n"
