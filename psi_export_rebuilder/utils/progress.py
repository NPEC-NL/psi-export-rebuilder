from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterable, Iterator, Optional, TypeVar

T = TypeVar('T')

try:  # pragma: no cover
    from tqdm.auto import tqdm as _tqdm  # type: ignore
except Exception:  # pragma: no cover
    _tqdm = None


def log(message: str, *, verbose: int = 1, level: int = 1) -> None:
    if verbose >= level:
        print(message)


@dataclass
class ProgressConfig:
    enabled: bool = True
    verbose: int = 1
    desc: str = ''
    unit: str = 'item'
    total: Optional[int] = None
    total_bytes: Optional[int] = None


class _NullProgress:
    def update(self, _n: int = 1) -> None:
        return None

    def close(self) -> None:
        return None


@contextmanager
def progress_bar(*, enabled: bool = True, verbose: int = 1, desc: str = '', unit: str = 'item', total: Optional[int] = None, total_bytes: Optional[int] = None):
    if enabled and _tqdm is not None:
        kwargs = {'desc': desc, 'unit': unit}
        if total_bytes is not None:
            kwargs['total'] = total_bytes
            kwargs['unit'] = 'B'
            kwargs['unit_scale'] = True
            kwargs['unit_divisor'] = 1024
        elif total is not None:
            kwargs['total'] = total
        bar = _tqdm(**kwargs)
        try:
            yield bar
        finally:
            bar.close()
        return

    if enabled and verbose >= 1:
        label = desc or 'Progress'
        if total_bytes is not None:
            print(f'{label}: starting ({total_bytes} bytes)')
        elif total is not None:
            print(f'{label}: starting ({total} {unit})')
        else:
            print(f'{label}: starting')
    try:
        yield _NullProgress()
    finally:
        if enabled and verbose >= 1:
            label = desc or 'Progress'
            print(f'{label}: done')


def iter_with_progress(items: Iterable[T], *, enabled: bool = True, verbose: int = 1, desc: str = '', unit: str = 'item', total: Optional[int] = None) -> Iterator[T]:
    if total is None:
        try:
            total = len(items)  # type: ignore[arg-type]
        except Exception:
            total = None
    with progress_bar(enabled=enabled, verbose=verbose, desc=desc, unit=unit, total=total) as pb:
        for item in items:
            yield item
            pb.update(1)


class ProgressBar:
    """Backward-compatible lightweight progress wrapper.

    Public scripts and modules in older package revisions imported ``ProgressBar``
    with an ``advance()`` method. The public release now uses ``progress_bar()``
    and ``iter_with_progress()``. This wrapper preserves the old interface so
    guided scripts and selection helpers continue to work.
    """

    def __init__(self, total: Optional[int] = None, *, enabled: bool = True, prefix: str = 'Progress', unit: str = 'item', verbose: int = 1):
        self._cm = progress_bar(enabled=enabled, verbose=verbose, desc=prefix, unit=unit, total=total)
        self._bar = self._cm.__enter__()

    def advance(self, n: int = 1) -> None:
        self._bar.update(n)

    def update(self, n: int = 1) -> None:
        self._bar.update(n)

    def close(self) -> None:
        try:
            self._cm.__exit__(None, None, None)
        finally:
            self._cm = None
            self._bar = _NullProgress()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False
