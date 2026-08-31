"""Adapter interface.

Adapters translate PSI module-specific export structures into a normalized representation.

For MVP we only implement HADES.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional


@dataclass(frozen=True)
class SensorDecl:
    """A sensor module in a PSI export."""

    name: str  # e.g. FC1, ROOT1
    measurement_dir: Path
    analysis_dir: Path


class PsiAdapter:
    """Abstract adapter."""

    def __init__(self, user_export_root: Path):
        self.user_export_root = user_export_root

    # Backwards-compatible alias used by some modules (e.g., linking code).
    # Prefer `user_export_root` in new code.
    @property
    def root(self) -> Path:
        return self.user_export_root

    def module_name(self) -> str:
        raise NotImplementedError

    def sensors(self) -> list[SensorDecl]:
        raise NotImplementedError

    def tray_profiles_dir(self) -> Optional[Path]:
        return None

    def iter_root_files(self) -> Iterable[Path]:
        """Files located at the export root (protocol logs, xlsx, boxeed seed images)."""
        raise NotImplementedError

    def detect_unused_sensors(self) -> list[str]:
        """Return sensor names that appear present but are unused (Measurement empty)."""
        raise NotImplementedError

    def root_fec_used(self, sensor_name: str) -> bool:
        """Return whether a given ROOT sensor should be treated as using vendor fish-eye correction.

        HADES defaults to False for ROOT1/ROOT2. Other PSI systems can override this in a
        custom adapter without changing the public rebuild pipeline. The current release logic
        still prefers ``*_Original.tif`` when present, but this flag documents the expected
        system behavior and gives future adapters a stable extension point.
        """
        return False



@dataclass(frozen=True)
class TrayPlantRow:
    """Row describing a plant position on a PSI tray/plate.

    For HADES, TrayProfiles/*.xlsx are authoritative for:
    - how many plants are on a plate
    - plant instance identifiers (Plant ID)
    - position labels (A1..A5 etc.)

    We treat Plant ID as the stable observation unit identifier within the export.
    """

    position: str
    plant_id: str
    plant_name: Optional[str] = None
    plant_info: Optional[str] = None
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
