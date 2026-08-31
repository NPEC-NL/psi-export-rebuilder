#!/usr/bin/env bash
set -euo pipefail

# Smoke test runner for HADES exports.
#
# Usage:
#   ./scripts/smoke_test_hades.sh /path/to/USER_EXPORT /path/to/OUT_DIR [BACKUP_EXPORT]
#
# Notes:
# - Run on a copy of the export if you plan to use --remove-empty.

USER_EXPORT="${1:?USER_EXPORT required}"
OUT_DIR="${2:?OUT_DIR required}"
BACKUP_EXPORT="${3:-}"

mkdir -p "$OUT_DIR"

echo "[1/7] scan"
psi-rebuild scan --user-export "$USER_EXPORT" --out "$OUT_DIR/scan"

echo "[2/7] index"
psi-rebuild index --user-export "$USER_EXPORT" --out "$OUT_DIR/index"

echo "[3/7] transform: tables (xlsx/csv -> csv)"
psi-rebuild transform --user-export "$USER_EXPORT" --out "$OUT_DIR/transform" --xlsx-csv

echo "[4/7] qc: completeness + table checks"
psi-rebuild qc --user-export "$USER_EXPORT" --out "$OUT_DIR/qc" --csv-root "$OUT_DIR/transform/tables/csv" --round-check

echo "[4.5/7] link: analysis rows -> measurement files"
psi-rebuild link --user-export "$USER_EXPORT" --out "$OUT_DIR/link"

if [[ -n "$BACKUP_EXPORT" ]]; then
  echo "[5/7] map + qc mapping"
  psi-rebuild map --user-export "$USER_EXPORT" --backup-export "$BACKUP_EXPORT" --out "$OUT_DIR/map"
  psi-rebuild qc --user-export "$USER_EXPORT" --out "$OUT_DIR/qc_map" --mapping-dir "$OUT_DIR/map"
else
  echo "[5/7] map skipped (no backup export provided)"
fi

echo "[6/7] dedup"
psi-rebuild dedup --source-root "$USER_EXPORT" --out "$OUT_DIR/dedup" --keep-k 2

echo "[7/7] done"

echo "Outputs:"
find "$OUT_DIR" -maxdepth 2 -type f | sed "s|^$OUT_DIR/||" | sort
