"""QC: integrity/completeness of user-export <-> internal-backup mapping.

If you have both:
- user export
- internal backup export
and you generated a hash-based mapping (equivalence_map.tsv/json),
this QC summarizes how complete the mapping is.

Goal:
- give reviewers confidence that the public user export faithfully matches the
  internal backup
- detect missing/corrupt files early

This is a mechanical QC (not biological).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List


def qc_mapping_completeness(mapping_dir: Path, out_path: Path) -> Path:
    """Summarize mapping coverage.

    Expects mapping_dir produced by `psi-rebuild map`.

    Supported inputs (some may be missing depending on tool version):
      - mapping_summary.json (preferred)
      - equivalence_map.tsv
      - mapping.json (legacy full payload; used as fallback)

    Writes a JSON report.
    """
    mapping_dir = Path(mapping_dir)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    summary_path = mapping_dir / "mapping_summary.json"
    equiv_tsv = mapping_dir / "equivalence_map.tsv"
    legacy_json = mapping_dir / "mapping.json"

    report: Dict = {
        "mapping_dir": str(mapping_dir),
        "has_summary": summary_path.exists(),
        "has_equivalence_tsv": equiv_tsv.exists(),
        "has_mapping_json": legacy_json.exists(),
    }

    if summary_path.exists():
        try:
            report["mapping_summary"] = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception as e:
            report["mapping_summary_error"] = str(e)

    # Lightweight tsv stats
    if equiv_tsv.exists():
        try:
            lines = equiv_tsv.read_text(encoding="utf-8", errors="replace").splitlines()
            report["equivalence_rows"] = max(0, len(lines) - 1)
            report["equivalence_header"] = lines[0].split("\t") if lines else []
        except Exception as e:
            report["equivalence_read_error"] = str(e)

    # Fallback: parse legacy mapping.json if summary missing
    if not summary_path.exists() and legacy_json.exists():
        try:
            obj = json.loads(legacy_json.read_text(encoding="utf-8"))
            report["mapping_json_stats"] = obj.get("stats", {})
            report["mapping_entries"] = len(obj.get("entries", []) or [])
        except Exception as e:
            report["mapping_json_error"] = str(e)

    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path
