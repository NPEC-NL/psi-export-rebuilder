from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import stat


def _load_script_module():
    script = Path(__file__).resolve().parents[2] / 'scripts' / 'run_generate_output_product.py'
    spec = importlib.util.spec_from_file_location('rebuilder_run_generate_output_product_cache_test', script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_legacy_registry_cache_cleanup_removes_readonly_files(tmp_path: Path):
    mod = _load_script_module()
    pack = tmp_path / 'metadata' / '_registry_cache' / 'abc' / '.git' / 'objects' / 'pack' / 'pack-test.idx'
    pack.parent.mkdir(parents=True)
    pack.write_bytes(b'test')
    os.chmod(pack, stat.S_IREAD)

    result = mod._cleanup_registry_cache(tmp_path)

    assert result['removed'] is True
    assert not (tmp_path / 'metadata' / '_registry_cache').exists()


def test_legacy_registry_cache_permission_error_is_nonfatal(tmp_path: Path, monkeypatch):
    mod = _load_script_module()
    cache = tmp_path / 'metadata' / '_registry_cache'
    cache.mkdir(parents=True)
    (cache / 'locked.idx').write_bytes(b'x')

    def locked_rmtree(*args, **kwargs):
        raise PermissionError(5, 'Access is denied', str(cache / 'locked.idx'))

    monkeypatch.setattr(mod.shutil, 'rmtree', locked_rmtree)
    result = mod._cleanup_registry_cache(tmp_path)

    assert result['removed'] is False
    assert result['legacy_cache'] is True
    assert 'Stage 2 continued' in result['warning']
    assert 'PermissionError' in result['error']
