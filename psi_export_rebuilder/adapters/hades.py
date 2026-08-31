"""HADES adapter.

Implements parsing rules for the PSI HADES user-export layout.

Export root may contain sensor folders such as FC1, FC2, ROOT1, ROOT2, VNIR,
and VNIR2. Each present sensor folder may contain:

- Measurement/   raw sensor outputs
- Analysis/      parameter images, masks, exported tables

The export root may also contain:

- TrayProfiles/              plant and tray indexing tables
- *_ActionProtocol.txt       machine-action logs
- LiquidHandling.*           optional workflow spreadsheet export
- Seeding.*                  optional workflow spreadsheet export
- Seed_*_Side-0.jpg / Side-1.jpg   Boxeed seed images

Notes:
- FC Measurement contains FcTar archives and protocol files; the release logic
  keeps archives intact.
- ROOT Measurement may contain Original and FishEyeCorrected naming variants.
  In the HADES release logic, Original files are treated as authoritative raw
  images when present. If only FishEyeCorrected TIFFs are present, they are kept
  as the best available raw-image proxy for that export.
- VNIR Measurement contains paired Data/DarkCalibration/WhiteCalibration
  BIL/HDR files.
- Analysis folders may contain masks, parameter tables, and parameter images.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import csv

from openpyxl import load_workbook

from psi_export_rebuilder.adapters.base import PsiAdapter, SensorDecl, TrayPlantRow


_SENSOR_NAMES = ["FC1", "FC2", "ROOT1", "ROOT2", "VNIR", "VNIR2"]


@dataclass(frozen=True)
class ParsedAcquisitionName:
    """Parsed filename metadata for measurement acquisitions.

    PSI names encode:
    - machine/internal experiment id (numeric)
    - round number
    - timestamp
    - external experiment id + plate name (e.g., exp62_col_01)
    - sensor name (FC1/ROOT1/VNIR etc.)
    """

    machine_expid: str
    round: int
    ts: str  # YYYY-MM-DD_HH-MM-SS
    plate_name: str
    sensor: str
    rest: str


_RE_ACTION = re.compile(
    r"^(?P<machine>\d+)_(?P<round>\d+)_(?P<ts>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_ActionProtocol\.txt$"
)

_RE_SENSOR_FILE = re.compile(
    r"^(?P<machine>\d+)_(?P<round>\d+)_(?P<ts>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_(?P<plate>.+)_(?P<sensor>FC1|FC2|ROOT1|ROOT2|VNIR|VNIR2)_(?P<rest>.+)$"
)

_RE_BOXEED_IMG = re.compile(
    r"^Seed_(?P<ts>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})_Plant-(?P<plant>.+?)_Side-(?P<side>[01])\.jpg$",
    re.IGNORECASE,
)


class HadesAdapter(PsiAdapter):
    def __init__(self, user_export_root: Path, *, root_fec: Optional[dict[str, bool]] = None):
        super().__init__(user_export_root)
        default = {"ROOT1": False, "ROOT2": False}
        if root_fec:
            default.update({k: bool(v) for k, v in root_fec.items() if k in ("ROOT1", "ROOT2")})
        self._root_fec = default

    def module_name(self) -> str:
        return "HADES"

    def sensors(self) -> list[SensorDecl]:
        out: list[SensorDecl] = []
        for name in _SENSOR_NAMES:
            base = self.user_export_root / name
            if not base.exists():
                continue
            meas = base / "Measurement"
            ana = base / "Analysis"
            out.append(SensorDecl(name=name, measurement_dir=meas, analysis_dir=ana))
        return out

    def tray_profiles_dir(self) -> Optional[Path]:
        p = self.user_export_root / "TrayProfiles"
        return p if p.exists() else None

    def iter_root_files(self) -> Iterable[Path]:
        if not self.user_export_root.exists():
            return
        for p in self.user_export_root.iterdir():
            if p.is_file():
                yield p

    def root_fec_used(self, sensor_name: str) -> bool:
        return bool(self._root_fec.get(sensor_name, False))

    def detect_unused_sensors(self) -> list[str]:
        unused: list[str] = []
        for s in self.sensors():
            if not s.measurement_dir.exists():
                # if Measurement is missing, treat as unused
                unused.append(s.name)
                continue
            # 'unused' if Measurement has no files at all
            has_any_file = any(p.is_file() for p in s.measurement_dir.rglob("*"))
            if not has_any_file:
                unused.append(s.name)
        return unused

    # -------------------------
    # TrayProfiles parsing
    # -------------------------

    def iter_trayprofile_files(self) -> list[Path]:
        """Return TrayProfiles tables (either .xlsx or .csv)."""
        d = self.tray_profiles_dir()
        if not d:
            return []
        files = []
        files.extend([p for p in d.glob("*.xlsx") if p.is_file()])
        files.extend([p for p in d.glob("*.csv") if p.is_file()])
        return sorted(files)

    def parse_plate_name_from_trayprofile(self, path: Path) -> str:
        """Plate name is derived from TrayProfiles filename without extension.

        Example: TrayProfiles/exp62_cyp_01.xlsx -> exp62_cyp_01
        """
        return path.stem

    def load_trayprofiles(self) -> dict[str, list[TrayPlantRow]]:
        """Load tray profile xlsx files.

        Expected columns for HADES:
          Position | Plant ID | Plant Name | Plant Info | Valid From | Valid To

        Returns mapping: plate_name -> rows.
        """
        out: dict[str, list[TrayPlantRow]] = {}
        for xlsx in self.iter_trayprofile_files():
            plate = self.parse_plate_name_from_trayprofile(xlsx)
            rows: list[TrayPlantRow] = []
            if xlsx.suffix.lower() == ".xlsx":
                wb = load_workbook(xlsx, read_only=True, data_only=True)
                try:
                    ws = wb.worksheets[0]
                    headers = [
                        str(c).strip() if c is not None else ""
                        for c in next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
                    ]
                    idx = {h: i for i, h in enumerate(headers) if h}
                    if "Position" not in idx or "Plant ID" not in idx:
                        out[plate] = rows
                        continue
                    for r in ws.iter_rows(min_row=2, values_only=True):
                        if r is None:
                            continue
                        pos = r[idx["Position"]]
                        pid = r[idx["Plant ID"]]
                        if pos in (None, "") or pid in (None, ""):
                            continue
                        plant_name = r[idx.get("Plant Name", -1)] if "Plant Name" in idx else None
                        plant_info = r[idx.get("Plant Info", -1)] if "Plant Info" in idx else None
                        valid_from = r[idx.get("Valid From", -1)] if "Valid From" in idx else None
                        valid_to = r[idx.get("Valid To", -1)] if "Valid To" in idx else None
                        rows.append(
                            TrayPlantRow(
                                position=str(pos),
                                plant_id=str(pid),
                                plant_name=str(plant_name) if plant_name not in (None, "") else None,
                                plant_info=str(plant_info) if plant_info not in (None, "") else None,
                                valid_from=str(valid_from) if valid_from not in (None, "") else None,
                                valid_to=str(valid_to) if valid_to not in (None, "") else None,
                            )
                        )
                finally:
                    try:
                        wb.close()
                    except Exception:
                        pass
            else:
                # CSV trayprofiles
                with xlsx.open("r", encoding="utf-8", errors="replace", newline="") as f:
                    reader = csv.reader(f)
                    try:
                        headers = next(reader)
                    except StopIteration:
                        out[plate] = rows
                        continue
                    headers = [h.strip() for h in headers]
                    idx = {h: i for i, h in enumerate(headers) if h}
                    if "Position" not in idx or "Plant ID" not in idx:
                        out[plate] = rows
                        continue
                    for r in reader:
                        if not r:
                            continue
                        pos = r[idx["Position"]] if idx["Position"] < len(r) else ""
                        pid = r[idx["Plant ID"]] if idx["Plant ID"] < len(r) else ""
                        if pos in (None, "") or pid in (None, ""):
                            continue
                        def _get(col: str):
                            i = idx.get(col)
                            if i is None or i >= len(r):
                                return None
                            v = r[i]
                            return v if v not in (None, "") else None

                        rows.append(
                            TrayPlantRow(
                                position=str(pos),
                                plant_id=str(pid),
                                plant_name=_get("Plant Name"),
                                plant_info=_get("Plant Info"),
                                valid_from=_get("Valid From"),
                                valid_to=_get("Valid To"),
                            )
                        )
            out[plate] = rows
        return out

    # -------------------------
    # Filename parsing
    # -------------------------

    def parse_action_protocol_name(self, filename: str) -> Optional[dict]:
        m = _RE_ACTION.match(filename)
        if not m:
            return None
        return {
            "machine_expid": m.group("machine"),
            "round": int(m.group("round")),
            "ts": m.group("ts"),
        }

    def parse_sensor_filename(self, filename: str) -> Optional[ParsedAcquisitionName]:
        m = _RE_SENSOR_FILE.match(filename)
        if not m:
            return None
        return ParsedAcquisitionName(
            machine_expid=m.group("machine"),
            round=int(m.group("round")),
            ts=m.group("ts"),
            plate_name=m.group("plate"),
            sensor=m.group("sensor"),
            rest=m.group("rest"),
        )

    def parse_boxeed_seed_image_name(self, filename: str) -> Optional[dict]:
        m = _RE_BOXEED_IMG.match(filename)
        if not m:
            return None
        return {
            "ts": m.group("ts"),
            "plant_id": m.group("plant"),
            "side": int(m.group("side")),
        }

    # -------------------------
    # Convenience helpers
    # -------------------------

    def boxeed_seed_images(self) -> list[Path]:
        """Return Boxeed seed images sitting at export root."""
        pat = re.compile(r"^Seed_.*_Side-[01]\.jpg$", re.IGNORECASE)
        out: list[Path] = []
        for p in self.iter_root_files():
            if pat.match(p.name):
                out.append(p)
        return sorted(out)

    def action_protocol_files(self) -> list[Path]:
        out: list[Path] = []
        for p in self.iter_root_files():
            if p.name.endswith("_ActionProtocol.txt"):
                out.append(p)
        return sorted(out)

    def liquid_handling_xlsx(self) -> Optional[Path]:
        for suf in (".xlsx", ".csv"):
            p = self.user_export_root / f"LiquidHandling{suf}"
            if p.exists():
                return p
        return None

    def seeding_xlsx(self) -> Optional[Path]:
        for suf in (".xlsx", ".csv"):
            p = self.user_export_root / f"Seeding{suf}"
            if p.exists():
                return p
        return None

    def sensor_measurement_files(self, sensor_name: str) -> list[Path]:
        """Enumerate raw sensor outputs relevant for rebuilding.

        This is intentionally conservative. If you want to keep additional raw files,
        extend these rules.
        """
        s = next((x for x in self.sensors() if x.name == sensor_name), None)
        if s is None or not s.measurement_dir.exists():
            return []

        if sensor_name.startswith("FC"):
            # Keep FcTar tarballs and protocol text
            out: list[Path] = []
            for p in s.measurement_dir.glob("*.tar"):
                out.append(p)
            for p in s.measurement_dir.glob("*Protocol*.txt"):
                out.append(p)
            return sorted(out)

        if sensor_name.startswith("ROOT"):
            # Prefer Original/*.tif. If only FishEyeCorrected TIFFs exist, keep those instead.
            # If the tree has already been cleaned/chunked, include the sensor-local _chunkstores.
            out: list[Path] = []
            chunkstores = s.measurement_dir.parent / "_chunkstores"
            if chunkstores.exists():
                out.extend(sorted([p for p in chunkstores.rglob('*') if p.is_file()]))
                return out

            def _collect(patterns: list[str]) -> list[Path]:
                found: list[Path] = []
                for pat in patterns:
                    found.extend(sorted(s.measurement_dir.glob(pat)))
                return found

            orig_dir = s.measurement_dir / "Original"
            if orig_dir.exists():
                out.extend(sorted(orig_dir.glob("*.tif")))
                out.extend(sorted(orig_dir.glob("*.tiff")))
                if out:
                    return out

            out.extend(_collect(["*_Original.tif", "*_Original.tiff"]))
            if out:
                return out

            # Fallback for exports where only vendor FishEyeCorrected TIFFs are present.
            out.extend(_collect(["*_FishEyeCorrected.tif", "*_FishEyeCorrected.tiff"]))
            return out

        if sensor_name.startswith("VNIR"):
            # Keep data + calibrations as delivered
            out: list[Path] = []
            # Some exports use fixed filenames (Data.hdr/bil).
            for name in ["Data.hdr", "Data.bil", "Data.BIL", "Data.HDR"]:
                p = s.measurement_dir / name
                if p.exists():
                    out.append(p)

            # HADES often uses per-round filenames, e.g. *_VNIR_Data.bil/.hdr
            out.extend(sorted(s.measurement_dir.glob("*_Data.bil")))
            out.extend(sorted(s.measurement_dir.glob("*_Data.hdr")))
            out.extend(sorted(s.measurement_dir.glob("*_Data.BIL")))
            out.extend(sorted(s.measurement_dir.glob("*_Data.HDR")))

            # Calibration pairs may appear either as files at Measurement root or inside subfolders.
            cal_patterns = ["*WhiteCalibration*.bil", "*WhiteCalibration*.hdr", "*DarkCalibration*.bil", "*DarkCalibration*.hdr"]
            for pat in cal_patterns:
                out.extend(sorted(s.measurement_dir.glob(pat)))

            for sub in ["DarkCalibration", "WhiteCalibration"]:
                d = s.measurement_dir / sub
                if d.exists():
                    out.extend(sorted(d.glob("*.hdr")))
                    out.extend(sorted(d.glob("*.bil")))
            return out

        # Unknown sensor
        return sorted([p for p in s.measurement_dir.rglob("*") if p.is_file()])

    def sensor_analysis_files(self, sensor_name: str, *, include_parameter_images: bool = False) -> list[Path]:
        """Enumerate analysis-side files (tables, masks, small parameter images).

        For HADES:
        - FC Analysis/ParameterImages may be huge and not used for your ML pipeline.
        - VNIR Analysis/RgbImages are small visuals and can be included.
        """
        s = next((x for x in self.sensors() if x.name == sensor_name), None)
        if s is None or not s.analysis_dir.exists():
            return []

        out: list[Path] = []
        # Always include xlsx tables, masks, xsel
        for ext in ("*.xlsx", "*.csv", "*.tsv", "*.xsel", "*.png", "*.jpg", "*.jpeg", "*.txt", "*.json"):
            out.extend([p for p in s.analysis_dir.rglob(ext) if p.is_file()])

        if not include_parameter_images:
            # Exclude FC/ParameterImages and any large fimg.
            pr = s.analysis_dir / "ParameterImages"
            if pr.exists():
                excluded = set([p for p in pr.rglob("*") if p.is_file()])
                out = [p for p in out if p not in excluded]
            out = [p for p in out if p.suffix.lower() != ".fimg"]

        return sorted(set(out))

    def sensor_packaged_archive_files(self, sensor_name: str) -> list[Path]:
        """Return sensor-local archives created by final packaging.

        The normal measurement/analysis enumerators walk open PSI export folders.
        After ``compress_hades_tree`` runs, large sensor subtrees are represented
        by files such as ``FC1/Measurement.tar.zst`` and
        ``FC1/Analysis/ParameterImages.tar.zst``.  These files are part of the
        deposited package and must be indexed even though the original folders
        no longer exist.
        """
        sensor_root = self.user_export_root / sensor_name
        if not sensor_root.exists():
            return []

        out: list[Path] = []
        for name in ("Measurement.tar", "Measurement.tar.zst"):
            p = sensor_root / name
            if p.is_file():
                out.append(p)

        analysis_root = sensor_root / "Analysis"
        if analysis_root.exists():
            for p in analysis_root.rglob("*"):
                if not p.is_file():
                    continue
                lower = p.name.lower()
                if lower.endswith(".tar") or lower.endswith(".tar.zst"):
                    out.append(p)

        return sorted(set(out))
