from __future__ import annotations

import json
import os
import platform
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_size(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
        total = 0
        for p in path.rglob('*'):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return total
    except Exception:
        return 0


def _count_files(path: Path) -> int:
    try:
        if path.is_file():
            return 1
        return sum(1 for p in path.rglob('*') if p.is_file())
    except Exception:
        return 0


def describe_path(path: str | Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    p = Path(path)
    if not p.exists():
        return {'path': str(p), 'exists': False}
    return {
        'path': str(p),
        'exists': True,
        'kind': 'dir' if p.is_dir() else 'file',
        'size_bytes': _safe_size(p),
        'file_count': _count_files(p),
    }




def size_savings(before: str | Path | None, after: str | Path | None) -> dict[str, Any] | None:
    b = describe_path(before)
    a = describe_path(after)
    if not b or not a or not b.get("exists") or not a.get("exists"):
        return None
    before_size = int(b.get("size_bytes") or 0)
    after_size = int(a.get("size_bytes") or 0)
    saved = before_size - after_size
    pct = (saved / before_size * 100.0) if before_size > 0 else None
    return {
        'before': b,
        'after': a,
        'before_size_bytes': before_size,
        'after_size_bytes': after_size,
        'saved_bytes': saved,
        'saved_percent': round(pct, 3) if pct is not None else None,
    }


def load_run_report(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def merge_run_reports(previous: dict[str, Any], current: dict[str, Any], *, mode: str = 'append') -> dict[str, Any]:
    merged = dict(previous)
    merged['status'] = current.get('status', previous.get('status', 'unknown'))
    merged['finished_utc'] = current.get('finished_utc', previous.get('finished_utc'))
    merged['resource_end'] = current.get('resource_end', previous.get('resource_end'))
    merged['duration_sec'] = round(float(previous.get('duration_sec', 0) or 0) + float(current.get('duration_sec', 0) or 0), 3)
    merged['notes'] = list(previous.get('notes', []) or []) + list(current.get('notes', []) or [])
    merged['steps'] = list(previous.get('steps', []) or []) + list(current.get('steps', []) or [])
    merged_outputs = dict(previous.get('outputs', {}) or {})
    merged_outputs.update(current.get('outputs', {}) or {})
    merged['outputs'] = merged_outputs
    settings = dict(previous.get('settings', {}) or {})
    settings.update(current.get('settings', {}) or {})
    merged['settings'] = settings
    if mode:
        merged.setdefault('continuations', []).append({
            'mode': mode,
            'created_utc': current.get('created_utc'),
            'finished_utc': current.get('finished_utc'),
        })
    return merged

def _resource_snapshot() -> dict[str, Any]:
    snap: dict[str, Any] = {}
    try:
        import resource  # type: ignore
        ru = resource.getrusage(resource.RUSAGE_SELF)
        snap['max_rss_kb'] = getattr(ru, 'ru_maxrss', None)
        snap['user_cpu_sec'] = getattr(ru, 'ru_utime', None)
        snap['system_cpu_sec'] = getattr(ru, 'ru_stime', None)
    except Exception:
        pass
    return snap


def _fmt_bytes(n: int | float | None) -> str:
    if n is None:
        return 'n/a'
    x = float(n)
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if abs(x) < 1024.0 or unit == 'TB':
            return f'{x:.1f} {unit}'
        x /= 1024.0
    return f'{x:.1f} TB'


@dataclass
class RunReportBuilder:
    run_name: str
    out_dir: Path
    inputs: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    report: dict[str, Any] = field(init=False)

    def __post_init__(self) -> None:
        self.out_dir = self.out_dir.resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.report = {
            'run_name': self.run_name,
            'created_utc': _utc_now(),
            'status': 'running',
            'inputs': self.inputs,
            'settings': self.settings,
            'system': {
                'python_version': sys.version.split()[0],
                'platform': platform.platform(),
            },
            'resource_start': _resource_snapshot(),
            'steps': [],
            'notes': self.notes,
            'outputs': {},
        }
        self._t0 = time.perf_counter()

    @contextmanager
    def step(self, name: str, **details: Any) -> Iterator[dict[str, Any]]:
        rec: dict[str, Any] = {
            'name': name,
            'start_utc': _utc_now(),
            'details': details or {},
            'status': 'running',
        }
        t0 = time.perf_counter()
        try:
            yield rec['details']
            rec['status'] = 'ok'
        except Exception as e:
            rec['status'] = 'error'
            rec['error'] = f'{type(e).__name__}: {e}'
            raise
        finally:
            rec['end_utc'] = _utc_now()
            rec['duration_sec'] = round(time.perf_counter() - t0, 3)
            self.report['steps'].append(rec)

    def add_note(self, text: str) -> None:
        self.report.setdefault('notes', []).append(text)

    def set_output(self, key: str, value: Any) -> None:
        self.report.setdefault('outputs', {})[key] = value

    def add_path_output(self, key: str, path: str | Path | None) -> None:
        self.set_output(key, describe_path(path))

    def finish(self, *, status: str = 'ok') -> dict[str, Path]:
        self.report['status'] = status
        self.report['finished_utc'] = _utc_now()
        self.report['duration_sec'] = round(time.perf_counter() - self._t0, 3)
        self.report['resource_end'] = _resource_snapshot()
        return write_run_report(self.report, self.out_dir / f'{self.run_name}')


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# Run report: {report.get('run_name', 'unknown')}")
    lines.append('')
    lines.append('## Summary')
    lines.append(f"- Status: **{report.get('status', 'unknown')}**")
    lines.append(f"- Created (UTC): `{report.get('created_utc', '')}`")
    if report.get('finished_utc'):
        lines.append(f"- Finished (UTC): `{report.get('finished_utc', '')}`")
    if report.get('duration_sec') is not None:
        lines.append(f"- Total duration: `{report.get('duration_sec')}` sec")
    lines.append('')

    if report.get('inputs'):
        lines.append('## Inputs')
        for k, v in report['inputs'].items():
            lines.append(f'- **{k}**: `{v}`')
        lines.append('')

    if report.get('settings'):
        lines.append('## Settings')
        for k, v in report['settings'].items():
            lines.append(f'- **{k}**: `{v}`')
        lines.append('')

    if report.get('notes'):
        lines.append('## Notes')
        for note in report['notes']:
            lines.append(f'- {note}')
        lines.append('')

    lines.append('## Steps')
    for step in report.get('steps', []):
        lines.append(f"### {step.get('name', 'step')}")
        lines.append(f"- Status: **{step.get('status', 'unknown')}**")
        if step.get('duration_sec') is not None:
            lines.append(f"- Duration: `{step.get('duration_sec')}` sec")
        if step.get('error'):
            lines.append(f"- Error: `{step.get('error')}`")
        details = step.get('details') or {}
        if details:
            lines.append('- Details:')
            for k, v in details.items():
                if isinstance(v, dict) and 'path' in v:
                    size = v.get('size_bytes')
                    fc = v.get('file_count')
                    lines.append(f"  - **{k}**: `{v.get('path')}` | exists={v.get('exists')} | files={fc} | size={_fmt_bytes(size)}")
                elif isinstance(v, dict) and 'saved_bytes' in v:
                    lines.append(f"  - **{k}**: before={_fmt_bytes(v.get('before_size_bytes'))}, after={_fmt_bytes(v.get('after_size_bytes'))}, saved={_fmt_bytes(v.get('saved_bytes'))} ({v.get('saved_percent')}%)")
                else:
                    lines.append(f'  - **{k}**: `{v}`')
        lines.append('')

    outputs = report.get('outputs') or {}
    if outputs:
        lines.append('## Outputs')
        for k, v in outputs.items():
            if isinstance(v, dict) and 'path' in v:
                lines.append(f"- **{k}**: `{v.get('path')}` | exists={v.get('exists')} | files={v.get('file_count')} | size={_fmt_bytes(v.get('size_bytes'))}")
            else:
                lines.append(f'- **{k}**: `{v}`')
        lines.append('')

    if report.get('resource_end'):
        lines.append('## Resource snapshot')
        rs = report['resource_end']
        if rs.get('max_rss_kb') is not None:
            lines.append(f"- Peak RSS (reported by process): `{rs['max_rss_kb']}` KB")
        if rs.get('user_cpu_sec') is not None:
            lines.append(f"- User CPU time: `{rs['user_cpu_sec']}` sec")
        if rs.get('system_cpu_sec') is not None:
            lines.append(f"- System CPU time: `{rs['system_cpu_sec']}` sec")
        lines.append('')

    return '\n'.join(lines).rstrip() + '\n'


def write_run_report(report: dict[str, Any], out_base: Path) -> dict[str, Path]:
    out_base.parent.mkdir(parents=True, exist_ok=True)
    json_path = out_base.with_suffix('.json')
    md_path = out_base.with_suffix('.md')
    json_path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    md_path.write_text(render_markdown(report), encoding='utf-8')
    return {'json': json_path, 'md': md_path}
