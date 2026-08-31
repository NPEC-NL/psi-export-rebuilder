"""QC for PSI internal backup convertReport.xml.

The PSI internal backup format includes a convertReport.xml that lists files
expected under BackupedFiles/.

This QC does *not* try to interpret the PSI-specific "remote" paths. It only
checks consistency between:
- the FileConvertTable listing (local filenames)
- an on-disk BackupedFiles/ directory (optional)

This is useful for:
- sanity checking an original backup export
- verifying that a regenerated backup export is internally consistent
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, Optional


def _parse_convert_report(convert_report_xml: Path) -> dict:
    tree = ET.parse(convert_report_xml)
    root = tree.getroot()

    file_table = root.find("FileConvertTable")
    if file_table is None:
        raise ValueError("convertReport.xml missing <FileConvertTable>")

    requested = int(file_table.attrib.get("FileNumber", "0"))
    files = []
    for f in file_table.findall("File"):
        remote = f.attrib.get("remote", "")
        local = f.attrib.get("local", "")
        if local:
            files.append({"local": local, "remote": remote})

    return {
        "exp_id": root.attrib.get("expId"),
        "created": root.attrib.get("created"),
        "requested_file_count": requested,
        "file_entries_count": len(files),
        "files": files,
    }


def qc_convert_report_consistency(
    *,
    convert_report_xml: Path,
    out_path: Path,
    backupedfiles_dir: Optional[Path] = None,
) -> Path:
    """Write a QC json report."""

    parsed = _parse_convert_report(convert_report_xml)
    locals_list = [x["local"] for x in parsed["files"]]

    report: Dict[str, object] = {
        "convert_report": {
            "path": str(convert_report_xml),
            "exp_id": parsed.get("exp_id"),
            "created": parsed.get("created"),
            "requested_file_count": parsed["requested_file_count"],
            "file_entries_count": parsed["file_entries_count"],
            "file_number_matches_entries": parsed["requested_file_count"] == parsed["file_entries_count"],
        }
    }

    if backupedfiles_dir is not None and backupedfiles_dir.exists():
        present = {p.name for p in backupedfiles_dir.iterdir() if p.is_file()}
        requested_set = set(locals_list)
        missing = sorted(requested_set - present)
        extra = sorted(present - requested_set)

        report["backupedfiles"] = {
            "path": str(backupedfiles_dir),
            "present_file_count": len(present),
            "missing_from_folder_count": len(missing),
            "extra_in_folder_count": len(extra),
            "missing_from_folder": missing[:500],
            "extra_in_folder": extra[:500],
            "note": "Lists are capped to 500 to keep the report readable.",
        }
    else:
        report["backupedfiles"] = {
            "path": str(backupedfiles_dir) if backupedfiles_dir is not None else None,
            "present": False,
        }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return out_path
