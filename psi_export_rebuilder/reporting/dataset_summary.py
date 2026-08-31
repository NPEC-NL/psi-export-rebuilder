from __future__ import annotations

import csv
import json
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from psi_export_rebuilder import __version__
from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.packaging.dataset_state import dataset_metadata_json_path
from psi_export_rebuilder.metadata.review import normalize_persons

BIOLOGICAL_FIELDS = (
    'species',
    'genotype',
    'treatment',
    'microbe_strain',
    'inoculum',
    'media',
)

MODALITY_LABELS = {
    'ROOT': 'transmitted-light RootCam imaging',
    'FC': 'fluorescence imaging',
    'VNIR': 'VNIR hyperspectral imaging',
}


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _extract_template_value(value: Any) -> Any:
    if isinstance(value, dict):
        if 'value' in value:
            return value.get('value')
        return {
            key: _extract_template_value(child)
            for key, child in value.items()
            if not str(key).startswith('_')
        }
    if isinstance(value, list):
        return [_extract_template_value(child) for child in value]
    return value


def _nonblank(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip()) and value.strip().upper() not in {'TBD', 'TODO', 'CHANGE_ME'}
    return True


def _overlay_nonblank(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _overlay_nonblank(dict(out[key]), value)
        elif _nonblank(value):
            out[key] = value
    return out


def preferred_review_dir(dataset_root: Path) -> Path | None:
    dataset_root = Path(dataset_root)
    for candidate in (
        dataset_root / 'metadata',
        dataset_root / 'metadata_review',
        dataset_root / 'metadata_review' / 'metadata_review',
    ):
        if candidate.exists() and candidate.is_dir():
            if (candidate / 'dataset_metadata_template.json').exists() or (candidate / 'external_metadata_template.csv').exists():
                return candidate
    return None


def collect_metadata_values(dataset_root: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """Collect current metadata values, preferring editable Stage-2 inputs over stale generated values.

    ``metadata/dataset.json`` is used as a generated baseline.  The current editable
    ``dataset_metadata_template.json`` is overlaid on top so that a README refresh reflects
    the latest human edits even if the full metadata bundle cannot yet be rebuilt.
    """
    dataset_root = Path(dataset_root)
    generated_path = dataset_metadata_json_path(dataset_root)
    generated = _load_json(generated_path) if generated_path.exists() else {}

    review_dir = preferred_review_dir(dataset_root)
    template_path = review_dir / 'dataset_metadata_template.json' if review_dir else None
    template_values: dict[str, Any] = {}
    if template_path and template_path.exists():
        raw = _load_json(template_path)
        template_values = {
            'bundle': _extract_template_value(raw.get('bundle', {})),
            'investigation': _extract_template_value(raw.get('investigation', {})),
            'study': _extract_template_value(raw.get('study', {})),
            'persons': normalize_persons(raw.get('persons', [])),
        }

    bundle = template_values.get('bundle') or {}
    meta = dict(generated)
    for src_key, dst_key in (
        ('dataset_id', 'dataset_id'),
        ('title', 'title'),
        ('version', 'version'),
        ('citation', 'citation'),
    ):
        if _nonblank(bundle.get(src_key)):
            meta[dst_key] = bundle[src_key]

    investigation = _overlay_nonblank(dict(generated.get('investigation') or {}), dict(template_values.get('investigation') or {}))
    study = _overlay_nonblank(dict(generated.get('study') or {}), dict(template_values.get('study') or {}))
    if investigation:
        meta['investigation'] = investigation
    if study:
        meta['study'] = study
    persons = normalize_persons(template_values.get('persons') or [])
    if persons:
        meta['persons'] = persons
    if _nonblank(investigation.get('license')):
        meta['license'] = investigation.get('license')

    sources: dict[str, str] = {}
    if generated_path.exists():
        sources['generated_dataset_json'] = str(generated_path)
    if template_path and template_path.exists():
        sources['dataset_metadata_template'] = str(template_path)
    return meta, sources


def _read_external_metadata(path: Path) -> list[dict[str, str]]:
    try:
        with path.open('r', encoding='utf-8-sig', errors='replace', newline='') as handle:
            reader = csv.DictReader(handle)
            rows: list[dict[str, str]] = []
            for row in reader:
                if not isinstance(row, dict):
                    continue
                clean = {str(k): '' if v is None else str(v).strip() for k, v in row.items() if k is not None}
                if any(clean.values()):
                    rows.append(clean)
            return rows
    except Exception:
        return []


def _unique_values(rows: list[dict[str, str]], field: str) -> list[str]:
    values: OrderedDict[str, None] = OrderedDict()
    for row in rows:
        value = (row.get(field) or '').strip()
        if value:
            values.setdefault(value, None)
    return list(values.keys())


def summarize_external_metadata(dataset_root: Path) -> dict[str, Any]:
    dataset_root = Path(dataset_root)
    review_dir = preferred_review_dir(dataset_root)
    path = review_dir / 'external_metadata_template.csv' if review_dir else None
    if path is None or not path.exists():
        return {
            'available': False,
            'path': '',
            'row_count': 0,
            'tray_count': None,
            'observation_unit_count': None,
            'study_ids': [],
            'distinct': {},
            'condition_combination_count': None,
        }

    rows = _read_external_metadata(path)
    distinct = {field: _unique_values(rows, field) for field in BIOLOGICAL_FIELDS}
    combos: OrderedDict[tuple[str, ...], None] = OrderedDict()
    for row in rows:
        combo = tuple((row.get(field) or '').strip() for field in BIOLOGICAL_FIELDS)
        if any(combo):
            combos.setdefault(combo, None)

    return {
        'available': True,
        'path': str(path),
        'row_count': len(rows),
        'tray_count': len(_unique_values(rows, 'tray_id')),
        'observation_unit_count': len(_unique_values(rows, 'observation_unit_id')),
        'study_ids': _unique_values(rows, 'study_id'),
        'distinct': distinct,
        'condition_combination_count': len(combos),
    }


def _qc_completeness(dataset_root: Path) -> dict[str, Any]:
    path = Path(dataset_root) / 'qc' / 'qc_completeness.json'
    return _load_json(path) if path.exists() else {}


def _manifest_rounds(dataset_root: Path) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    manifest = Path(dataset_root) / 'index' / 'manifest.jsonl'
    if not manifest.exists():
        return out
    try:
        with manifest.open('r', encoding='utf-8') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                sensor = str(rec.get('sensor') or '').strip()
                value = rec.get('round')
                if not sensor or value in (None, ''):
                    continue
                try:
                    round_no = int(value)
                except Exception:
                    continue
                out.setdefault(sensor, set()).add(round_no)
    except Exception:
        return {}
    return out


def _detect_boxeed(dataset_root: Path) -> bool:
    data_root = Path(dataset_root) / 'data'
    if not data_root.exists():
        return False
    for name in ('Seeding.xlsx', 'Seeding.csv'):
        if (data_root / name).exists():
            return True
    try:
        adapter = HadesAdapter(data_root)
        return any(adapter.parse_boxeed_seed_image_name(path.name) is not None for path in adapter.iter_root_files())
    except Exception:
        return False


def summarize_acquisition(dataset_root: Path) -> dict[str, Any]:
    dataset_root = Path(dataset_root)
    qc = _qc_completeness(dataset_root)
    measurement_summary = qc.get('measurement_summary') if isinstance(qc.get('measurement_summary'), dict) else {}
    rounds: dict[str, list[int]] = {}
    sensors: list[str] = []
    for sensor, info in sorted(measurement_summary.items()):
        if not isinstance(info, dict):
            continue
        sensor_rounds: list[int] = []
        for value in info.get('rounds', []) or []:
            try:
                sensor_rounds.append(int(value))
            except Exception:
                continue
        parsed_count = int(info.get('measurement_files_parsed') or 0)
        if parsed_count > 0 or sensor_rounds:
            sensors.append(str(sensor))
        if sensor_rounds:
            rounds[str(sensor)] = sorted(set(sensor_rounds))

    # Datarepo manifests retain round-bearing files and are a useful fallback.  Archive-mode
    # products usually obtain this information from the Stage-1 QC report created before
    # folder bundling/chunking.
    manifest_rounds = _manifest_rounds(dataset_root)
    for sensor, values in manifest_rounds.items():
        if sensor not in sensors:
            sensors.append(sensor)
        rounds.setdefault(sensor, sorted(values))

    # Last fallback: report top-level PlantScreen sensor folders even when rounds are no
    # longer recoverable from the packaged tree.
    data_root = dataset_root / 'data'
    if data_root.exists():
        try:
            adapter = HadesAdapter(data_root)
            for decl in adapter.sensors():
                if decl.name not in sensors and any(path.is_file() for path in (data_root / decl.name).rglob('*')):
                    sensors.append(decl.name)
        except Exception:
            pass

    sensors = sorted(dict.fromkeys(sensors))
    modalities: list[str] = []
    for sensor in sensors:
        label = None
        upper = sensor.upper()
        for prefix, modality in MODALITY_LABELS.items():
            if upper.startswith(prefix):
                label = modality
                break
        if label and label not in modalities:
            modalities.append(label)
    boxeed = _detect_boxeed(dataset_root)
    if boxeed:
        modalities.append('Boxeed seed imaging')

    return {
        'sensors': sensors,
        'modalities': modalities,
        'rounds_by_sensor': rounds,
        'round_count_by_sensor': {sensor: len(values) for sensor, values in rounds.items()},
        'boxeed_used': boxeed,
        'qc_tray_count': qc.get('trayprofiles_plate_count'),
        'qc_observation_unit_count': qc.get('trayprofiles_total_plants'),
    }


def collect_dataset_summary(dataset_root: Path) -> dict[str, Any]:
    dataset_root = Path(dataset_root)
    meta, metadata_sources = collect_metadata_values(dataset_root)
    external = summarize_external_metadata(dataset_root)
    acquisition = summarize_acquisition(dataset_root)
    exp = meta.get('experimental_indexing') if isinstance(meta.get('experimental_indexing'), dict) else {}

    tray_count = external.get('tray_count')
    if tray_count is None:
        tray_count = acquisition.get('qc_tray_count')
    if tray_count is None:
        tray_count = exp.get('plate_count')

    ou_count = external.get('observation_unit_count')
    if ou_count is None:
        ou_count = acquisition.get('qc_observation_unit_count')
    if ou_count is None:
        ou_count = exp.get('observation_unit_count')

    study_ids = external.get('study_ids') or exp.get('study_ids') or []
    sensors = acquisition.get('sensors') or exp.get('sensors_used') or exp.get('sensors_present') or []
    modalities = acquisition.get('modalities') or []

    generated_json = dataset_metadata_json_path(dataset_root)
    current_input_paths = []
    review_dir = preferred_review_dir(dataset_root)
    if review_dir is not None:
        for name in ('dataset_metadata_template.json', 'external_metadata_template.csv', 'trayprofiles_review.csv'):
            candidate = review_dir / name
            if candidate.exists():
                current_input_paths.append(candidate)
    metadata_bundle_current = False
    if generated_json.exists():
        try:
            generated_mtime = generated_json.stat().st_mtime
            metadata_bundle_current = all(generated_mtime >= path.stat().st_mtime for path in current_input_paths)
        except OSError:
            metadata_bundle_current = False

    return {
        'summary_generated_utc': now_utc_iso(),
        'rebuilder_version': __version__,
        'metadata_bundle_generated': generated_json.exists(),
        'metadata_bundle_current': metadata_bundle_current,
        'metadata_sources': metadata_sources,
        'title': meta.get('title') or dataset_root.name,
        'dataset_id': meta.get('dataset_id') or 'unknown-dataset',
        'bundle_version': meta.get('version') or 'unknown',
        'dataset_created_utc': meta.get('created_utc') or '',
        'citation': meta.get('citation') or 'Citation to be added.',
        'license': meta.get('license') or 'License to be added.',
        'investigation': meta.get('investigation') or {},
        'study': meta.get('study') or {},
        'persons': meta.get('persons') or [],
        'source_exports': meta.get('source_exports') or {},
        'study_ids': list(study_ids),
        'tray_count': tray_count,
        'observation_unit_count': ou_count,
        'sensors': list(sensors),
        'modalities': list(modalities),
        'rounds_by_sensor': acquisition.get('rounds_by_sensor') or {},
        'round_count_by_sensor': acquisition.get('round_count_by_sensor') or {},
        'external_metadata': external,
    }
