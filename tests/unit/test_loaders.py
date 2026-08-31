from pathlib import Path
import io
import struct
import tarfile

import numpy as np

from psi_export_rebuilder.loaders import load_bil_with_hdr, load_dumm_image, load_first_dumm_from_tar, read_fimg


def test_fc_loaders_roundtrip(tmp_path: Path):
    data = (np.arange(12, dtype=np.uint16).reshape(3, 4))
    dumm = tmp_path / 'sample.dumm'
    with dumm.open('wb') as f:
        f.write(struct.pack('iiii', 4, 3, 16, 2))
        data.tofile(f)
    img, width, height, bits = load_dumm_image(dumm, pad_width_right=0)
    assert img.shape == (3, 4)
    assert width == 4 and height == 3 and bits == 16
    assert np.array_equal(img, data)

    tar_path = tmp_path / 'sample.tar'
    with tarfile.open(tar_path, 'w') as tar:
        tar.add(dumm, arcname='inside/sample.dumm')
    img2, width2, height2, bits2, member = load_first_dumm_from_tar(tar_path, pad_width_right=0)
    assert member.endswith('sample.dumm')
    assert np.array_equal(img2, data)

    fimg = tmp_path / 'sample.fimg'
    with fimg.open('wb') as f:
        f.write(struct.pack('i', 4))
        f.write(struct.pack('i', 3))
        data.astype(np.float32).tofile(f)
    img3 = read_fimg(fimg, pad_width_right=0)
    assert np.array_equal(img3, data.astype(np.float32))


def test_vnir_loader_parses_custom_hdr_and_bil(tmp_path: Path):
    hdr = tmp_path / 'sample.hdr'
    hdr.write_text('''NCOLS 2\nNROWS 2\nNBANDS 3\nNBITS 16\nWAVELENGTHS\n500.0\n600.0\n700.0\n''', encoding='utf-8')
    bil = tmp_path / 'sample.bil'
    cube_expected = np.arange(12, dtype=np.uint16).reshape(2, 2, 3)
    bil_order = np.transpose(cube_expected, (0, 2, 1))
    bil_order.tofile(bil)
    cube, wavelengths, meta = load_bil_with_hdr(bil, hdr)
    assert cube.shape == (2, 2, 3)
    assert wavelengths == [500.0, 600.0, 700.0]
    assert meta['bands'] == 3
    assert np.array_equal(cube.astype(np.uint16), cube_expected)


def test_copied_minimal_loader_scripts_are_standalone(tmp_path: Path):
    import os
    import shutil
    import subprocess
    import sys

    scripts_dir = tmp_path / 'scripts'
    scripts_dir.mkdir()
    repo_scripts = Path(__file__).resolve().parents[2] / 'scripts'
    fc_script = scripts_dir / 'minimal_load_fc_raw.py'
    vnir_script = scripts_dir / 'minimal_load_vnir_raw.py'
    shutil.copy2(repo_scripts / fc_script.name, fc_script)
    shutil.copy2(repo_scripts / vnir_script.name, vnir_script)

    data = np.arange(6, dtype=np.uint16).reshape(2, 3)
    dumm = tmp_path / 'sample.dumm'
    with dumm.open('wb') as f:
        f.write(struct.pack('iiii', 3, 2, 16, 2))
        data.tofile(f)

    hdr = tmp_path / 'sample.hdr'
    hdr.write_text('NCOLS 2\nNROWS 1\nNBANDS 2\nNBITS 16\nWAVELENGTHS\n500\n600\n', encoding='utf-8')
    bil = tmp_path / 'sample.bil'
    np.arange(4, dtype=np.uint16).tofile(bil)

    env = dict(os.environ)
    env['PYTHONPATH'] = ''
    fc = subprocess.run([sys.executable, str(fc_script), str(dumm), '--pad-width-right', '0'], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert fc.returncode == 0, fc.stderr
    assert "'shape': [2, 3]" in fc.stdout

    vn = subprocess.run([sys.executable, str(vnir_script), str(bil), '--hdr', str(hdr)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert vn.returncode == 0, vn.stderr
    assert "'shape': [1, 2, 2]" in vn.stdout
