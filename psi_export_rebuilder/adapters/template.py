"""Template adapter for PSI systems other than HADES.

Copy this file when starting a new system adapter (for example a Helios-like layout
with /SC, /S3D and /RGB sensor folders), rename the class, and adjust the parsing
rules to match that system's export structure.

How to use this template
------------------------
1. Implement ``module_name()``, ``sensors()``, ``iter_root_files()``, and any
   system-specific filename parsing helpers.
2. Override ``sensor_measurement_files()`` and ``sensor_analysis_files()`` if the
   public rebuild should keep or prefer different file subsets.
3. Override ``root_fec_used()`` if your system truly relies on vendor fish-eye
   corrected TIFFs as the preferred raw image. The public rebuild pipeline will
   still prefer ``*_Original.tif`` when it exists, but this flag documents the
   system behavior and can be used by future system-specific logic.
4. Keep user-facing folder names stable. If a system exports unusual sensor names
   (for example ``SC``, ``S3D`` or ``RGB``), document the meaning in the README
   and specs folder rather than hiding the original names.

This file is intentionally not imported by the CLI. It is a starting point for
future public-release adapters.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

from psi_export_rebuilder.adapters.base import PsiAdapter, SensorDecl


class TemplatePsiAdapter(PsiAdapter):
    """Starting point for a new PSI-system adapter."""

    def module_name(self) -> str:
        return "TEMPLATE_SYSTEM"

    def sensors(self) -> list[SensorDecl]:
        # Replace with the actual sensor-folder structure used by the system.
        sensor_names: list[str] = []
        out: list[SensorDecl] = []
        for name in sensor_names:
            base = self.user_export_root / name
            if not base.exists():
                continue
            out.append(SensorDecl(name=name, measurement_dir=base / "Measurement", analysis_dir=base / "Analysis"))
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

    def detect_unused_sensors(self) -> list[str]:
        unused: list[str] = []
        for s in self.sensors():
            if not s.measurement_dir.exists():
                unused.append(s.name)
                continue
            has_any_file = any(p.is_file() for p in s.measurement_dir.rglob("*"))
            if not has_any_file:
                unused.append(s.name)
        return unused

    def root_fec_used(self, sensor_name: str) -> bool:
        # Override this if your system actually uses vendor fish-eye-corrected TIFFs.
        return False
