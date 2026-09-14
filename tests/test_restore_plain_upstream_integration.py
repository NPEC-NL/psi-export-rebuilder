"""Actual upstream/GDAL integration; skipped when the full repository or GDAL
is unavailable. Run this in the installed checkout before production release.
"""
from __future__ import annotations
import hashlib
import json
import shutil
import tarfile
from pathlib import Path

import pytest


def upstream():
    gdal = pytest.importorskip('osgeo.gdal', reason='actual GDAL bindings unavailable')
    np = pytest.importorskip('numpy')
    tif = pytest.importorskip('psi_export_rebuilder.transforms.tif_chunk', reason='full upstream repository unavailable')
    binary = pytest.importorskip('psi_export_rebuilder.transforms.binary_chunk')
    hashing = pytest.importorskip('psi_export_rebuilder.indexing.hash')
    return gdal,np,tif,binary,hashing


@pytest.mark.parametrize('prefilter',['none','shuffle','delta','delta+shuffle'])
def test_actual_upstream_root_binary_dedup_packaging_roundtrip(tmp_path,prefilter):
    gdal,np,tif,binary,hashing=upstream()
    from psi_export_rebuilder.packaging.restore_plain import restore_plain_dataset
    product=tmp_path/'product'
    data=product/'data'
    measurement=data/'ROOT1/Measurement'
    measurement.mkdir(parents=True)
    original=measurement/'tray_Original.tif'
    ds=gdal.GetDriverByName('GTiff').Create(str(original),20,48,1,gdal.GDT_UInt16,options=['COMPRESS=LZW'])
    arr=np.tile(np.arange(20,dtype=np.uint16),(48,1))
    ds.GetRasterBand(1).WriteArray(arr);ds.FlushCache();ds=None
    expected_pixels=hashing.hash_image_pixels_gdal(original,algo='sha256',block_rows=256)
    root_store=data/'ROOT1/_chunkstores/Measurement_chunkstore'
    tif.chunk_tiffs(user_root=measurement,chunk_root=root_store,chunk_rows=16,
                    pixel_hash_algo='sha256',compressor='zlib',level=6,prefilter=prefilter,
                    show_progress=False,verbose=0)
    obj=root_store/'o'/expected_pixels
    canonical=obj/'chunk_000000.bin';duplicate=obj/'chunk_000001.bin'
    assert canonical.read_bytes()==duplicate.read_bytes()
    payload=canonical.read_bytes()
    dedup=product/'reports/dedup/dedup_map.tsv';dedup.parent.mkdir(parents=True)
    dedup.write_text('removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n'
        +f'{duplicate.relative_to(data).as_posix()}\t{canonical.relative_to(data).as_posix()}\t'
        +f'{len(payload)}\t{hashlib.sha256(payload).hexdigest()}\n')
    duplicate.unlink();shutil.rmtree(measurement)
    fc=data/'FC1/Analysis/ParameterImages';fc.mkdir(parents=True)
    binary_payload=np.arange(100,dtype='<f4').tobytes()
    (fc/'a.fimg').write_bytes(binary_payload)
    binary_root=fc.with_name('ParameterImages_chunkstore')
    binary.chunk_directory(source_root=fc,chunk_root=binary_root,resolver=lambda p:(4,prefilter),
                           compressor='zlib',chunk_size=64,hash_algo='sha256',show_progress=False,verbose=0)
    shutil.rmtree(fc)
    with tarfile.open(data/'ROOT1/Measurement.tar','w') as tf:
        tf.add(root_store.parent,arcname='_chunkstores')
    shutil.rmtree(root_store.parent)
    with tarfile.open(binary_root.with_suffix('.tar'),'w') as tf:
        tf.add(binary_root,arcname=binary_root.name)
    shutil.rmtree(binary_root)
    report=restore_plain_dataset(product,tmp_path/'plain',verbose=0)
    restored=tmp_path/'plain/data/ROOT1/Measurement/tray_Original.tif'
    assert hashing.hash_image_pixels_gdal(restored)==expected_pixels
    assert (tmp_path/'plain/data/FC1/Analysis/ParameterImages/a.fimg').read_bytes()==binary_payload
    info=json.loads(report.read_text())
    assert info['chunks']['root_pixel_hash_verified']==1
    assert info['chunks']['binary_sha256_verified']==1
    assert info['dedup']['new_files']==1
    assert not list((tmp_path/'plain/data').rglob('*chunkstore*'))
