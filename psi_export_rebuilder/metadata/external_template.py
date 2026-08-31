"""Compatibility wrapper for external metadata template generation.

Researchers still need a simple template to fill experiment details that are not
captured by PSI itself (for example genotype or treatment annotations).

The authoritative implementation now lives in `metadata.observation_units`, which
uses stable observation-unit column names aligned with the newer metadata layer.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from psi_export_rebuilder.metadata.observation_units import write_external_metadata_template

__all__ = ["write_external_metadata_template"]
