from pathlib import Path
import struct
import numpy as np

from psi_export_rebuilder.packaging.finalize import cleanup_hades_tree, compress_hades_tree, decompress_hades_tree, restore_binary_measurements_from_chunkstores


def _write_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _make_fimg(path: Path, arr: np.ndarray):
    path.parent.mkdir(parents=True, exist_ok=True)
    h, w = arr.shape
    with path.open('wb') as f:
        f.write(struct.pack('i', w))
        f.write(struct.pack('i', h))
        arr.astype(np.float32).tofile(f)


def test_fc_and_vnir_optional_chunkstores_roundtrip(tmp_path: Path):
    root = tmp_path / 'USER_EXPORT'

    arr = np.arange(12, dtype=np.float32).reshape(3, 4)
    _make_fimg(root / 'FC1' / 'Analysis' / 'ParameterImages' / 'A.fimg', arr)
    _write_text(root / 'FC1' / 'Analysis' / 'Fc_Plant.csv', 'a,b\n1,2\n')

    bil = (np.arange(24, dtype=np.uint16) % 1024).tobytes()
    _write_bytes(root / 'VNIR' / 'Measurement' / 'Sample_Data.bil', bil)
    _write_text(root / 'VNIR' / 'Measurement' / 'Sample_Data.hdr', 'NCOLS 4\nNROWS 3\nNBANDS 2\nNBITS 16\nWAVELENGTHS\n500\n510\n')

    cleanup_hades_tree(root, tif_chunk=False, fc_fimg_chunk=True, vnir_bil_chunk=True, fc_fimg_prefilter='shuffle', vnir_bil_prefilter='delta', chunk_compressor='zlib')
    assert not (root / 'FC1' / 'Analysis' / 'ParameterImages').exists()
    assert (root / 'FC1' / 'Analysis' / 'ParameterImages_chunkstore' / 'index.jsonl').exists()
    assert not (root / 'VNIR' / 'Measurement').exists()
    assert (root / 'VNIR' / '_chunkstores' / 'Measurement_chunkstore' / 'index.jsonl').exists()

    compress_hades_tree(root, zstd_level=3)
    assert (root / 'FC1' / 'Analysis' / 'ParameterImages_chunkstore.tar').exists()
    assert (root / 'VNIR' / 'Measurement.tar').exists()

    decompress_hades_tree(root, remove_archives=False)
    restore_binary_measurements_from_chunkstores(root, overwrite=False)

    restored_fimg = root / 'FC1' / 'Analysis' / 'ParameterImages' / 'A.fimg'
    restored_bil = root / 'VNIR' / 'Measurement' / 'Sample_Data.bil'
    restored_hdr = root / 'VNIR' / 'Measurement' / 'Sample_Data.hdr'
    assert restored_fimg.exists()
    assert restored_bil.exists()
    assert restored_hdr.exists()
    assert restored_bil.read_bytes() == bil
