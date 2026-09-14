"""Independent contract fixtures, not a substitute for upstream GDAL integration.

These helpers use real arrays, TIFF files and zlib/zstd bytes. The canonical hash
serialization mirrors indexing/hash.py read from the public repository on
2026-09-11. TIFF writing uses tifffile, NOT the upstream GDAL writer. The optional
integration tests separately use upstream modules and actual GDAL when present.
"""
from __future__ import annotations
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import zlib
from pathlib import Path

import numpy as np
import tifffile

from psi_export_rebuilder.packaging.restore_plain import Backends


def put(path: Path, payload: str | bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload.encode() if isinstance(payload, str) else payload)
    return path


def package(tmp: Path):
    root = tmp / 'package'
    (root / 'data').mkdir(parents=True)
    put(root / 'reports/run_first.json', '{"dedup":false}')
    put(root / 'metadata/title.json', '{"title":"fixture"}')
    return root


def fingerprint(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def make_tar(path: Path, members: dict[str, bytes], zstd=False):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w') as tf:
        for name, payload in members.items():
            ti = tarfile.TarInfo(name); ti.size = len(payload)
            tf.addfile(ti, io.BytesIO(payload))
    data = raw.getvalue()
    if zstd:
        data = codec('zstd')[1](data)
    return put(path, data)


def codec(name, level=6):
    if name == 'zlib':
        return 'zlib', lambda b: zlib.compress(b, level), zlib.decompress
    def run(args, payload):
        return subprocess.run([shutil.which('zstd') or 'zstd', '-q', '-c', *args],
                              input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
    return 'zstd', lambda b: run([], b), lambda b: run(['-d'], b)


def transform(raw, prefilter, itemsize):
    data = raw
    if 'delta' in prefilter and itemsize > 1:
        arr = np.frombuffer(data, dtype=f'<u{itemsize}').copy()
        arr[1:] = arr[1:] - arr[:-1]
        data = arr.tobytes()
    if 'shuffle' in prefilter and itemsize > 1:
        data = b''.join(data[i::itemsize] for i in range(itemsize))
    return data


def invert(raw, prefilter, itemsize):
    data = raw
    if 'shuffle' in prefilter and itemsize > 1:
        arr = np.frombuffer(data, dtype='u1').reshape(itemsize, -1).T.copy()
        data = arr.tobytes()
    if 'delta' in prefilter and itemsize > 1:
        arr = np.frombuffer(data, dtype=f'<u{itemsize}')
        data = arr.cumsum(dtype=arr.dtype).tobytes()
    return data


def pixels_hash(arr, algo='sha256'):
    arr = np.asarray(arr)
    if arr.ndim == 2:
        arr = arr[np.newaxis, :, :]
    bands, height, width = arr.shape
    types = {'uint8':1, 'uint16':2, 'int16':3, 'uint32':4, 'int32':5, 'float32':6, 'float64':7}
    code = types[arr.dtype.name]
    h = hashlib.new(algo)
    h.update(f'{width}x{height}|bands={bands}'.encode()); h.update(b'\0')
    for i, band in enumerate(arr, 1):
        h.update(f'band={i}|dtype={code}'.encode()); h.update(b'\0')
        h.update(np.ascontiguousarray(band.astype(band.dtype.newbyteorder('<'))).tobytes())
    return h.hexdigest()


def read_hash(path, *, algo='sha256', block_rows=256):
    assert block_rows == 256
    arr = tifffile.imread(path)
    # Fixtures store multiband TIFFs in planar-separate (band-first) order.
    return pixels_hash(arr, algo)


def root_writer(path, obj):
    m = json.loads((obj / 'manifest.json').read_text())
    meta = m['meta']; bands = meta['bands']; w = meta['width']; h = meta['height']
    dt = np.dtype(meta['dtype_str']).newbyteorder('<')
    arr = np.empty((bands, h, w), dtype=dt)
    decode = codec(m['chunk_compressor'])[2]
    for i in range(m['chunk_count']):
        y = i * m['chunk_rows']; rows = min(m['chunk_rows'], h-y)
        raw = invert(decode((obj / f'chunk_{i:06d}.bin').read_bytes()), m['prefilter'], dt.itemsize)
        arr[:, y:y+rows, :] = np.frombuffer(raw, dtype=dt).reshape(bands, rows, w)
    params = {'planarconfig':'separate', 'photometric':'rgb'} if bands > 1 else {}
    tifffile.imwrite(path, arr if bands > 1 else arr[0], compression='deflate',
                     metadata={'restored':True}, byteorder='<', **params)


def hooks():
    return Backends(root_writer=root_writer, pixel_hash=read_hash)


def root_store(root, *, placement='ROOT1/_chunkstores/Measurement_chunkstore',
               filename='Tray01/image_Original.tif', rows=3, shape=(1, 8, 7),
               compressor='zlib', prefilter='shuffle', algo='sha256'):
    bands, height, width = shape
    arr = (np.arange(bands*height*width, dtype='uint16').reshape(shape) * 257) % 65535
    digest = pixels_hash(arr, algo)
    store = root / 'data' / placement
    obj = store / 'o' / digest
    manifest = {'version':3, 'pixel_hash_algo':algo, 'pixel_hash':digest,
        'created_utc':'2026-09-04T00:48:50+00:00',
        'meta':{'width':width,'height':height,'bands':bands,'gdal_dtype':2,'dtype_str':'uint16',
                'photometric':'MINISBLACK' if bands == 1 else 'RGB',
                'x_resolution':100.0,'y_resolution':100.0,'resolution_unit':None,'color_profile':None},
        'chunk_rows':rows,'chunk_count':(height+rows-1)//rows,
        'chunk_compressor':compressor,'compressor_level':6,'prefilter':prefilter,'storage_endian':'<',
        'vendor_tiff':{'driver':'GTiff','compress':'DEFLATE','rows_per_strip':1,
                       'photometric':'MINISBLACK' if bands == 1 else 'RGB'}}
    row = {'rel_path':filename,'pixel_hash':digest,'hash_algo':algo,
           'width':width,'height':height,'bands':bands,'dtype':'uint16',
           'created_utc':'2026-09-04T00:48:50+00:00'}
    put(obj / 'manifest.json', json.dumps(manifest))
    for i, y in enumerate(range(0,height,rows)):
        raw = np.ascontiguousarray(arr[:, y:y+rows, :]).astype('<u2').tobytes()
        put(obj / f'chunk_{i:06d}.bin', codec(compressor)[1](transform(raw,prefilter,2)))
    put(store / 'index.jsonl', json.dumps(row)+'\n')
    return store, row, manifest, arr


def binary_store(root, *, sensor='FC1', source_name='ParameterImages', filename='image.fimg',
                 payload=None, compressor='zlib', prefilter='shuffle', windows_report=False):
    payload = np.arange(60, dtype='<u4').tobytes() if payload is None else payload
    if sensor.startswith('FC'):
        place = f'{sensor}/Analysis/{source_name}_chunkstore'
        target = f'{sensor}/Analysis/{source_name}/{filename}'
    else:
        place = f'{sensor}/_chunkstores/Measurement_chunkstore'
        target = f'{sensor}/Measurement/{filename}'
    store = root/'data'/place
    itemsize = 4 if len(payload)%4 == 0 else 1
    row={'relative_path':filename,'size_bytes':len(payload),'itemsize':itemsize,
         'prefilter':prefilter,'compressor':compressor,'chunk_size':32,'chunks':[]}
    for start in range(0,len(payload),32):
        raw = payload[start:start+32]
        comp = codec(compressor)[1](transform(raw,prefilter,itemsize))
        key = hashlib.sha256(comp).hexdigest()
        put(store/'objects'/key, comp)
        row['chunks'].append({'object':key,'raw_nbytes':len(raw),'comp_nbytes':len(comp)})
    (store/'objects').mkdir(parents=True,exist_ok=True)
    put(store/'index.jsonl',json.dumps(row)+'\n')
    sr = f'X:/old/place/{source_name}'
    if windows_report:
        sr = sr.replace('/','\\')
    put(store/'report.json',json.dumps({'source_root':sr,'chunk_root':'old path','file_count':1}))
    return store, row, target, payload
