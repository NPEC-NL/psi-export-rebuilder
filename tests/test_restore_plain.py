"""Real file/array contract tests; see separate upstream GDAL integration tests."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import types
from pathlib import Path

import numpy as np
import pytest
import tifffile

from psi_export_rebuilder.packaging import restore_plain as rp
from psi_export_rebuilder.packaging import restore_plain_chunks as chunks
from plain_restore_fixtures import (
    binary_store, codec, fingerprint, hooks, invert, make_tar, package,
    pixels_hash, put, read_hash, root_store, root_writer,
)




def run(root, tmp, **kwargs):
    before = fingerprint(root)
    dest = tmp / 'plain'
    report = rp.restore_plain_dataset(root, dest, verbose=0, backends=hooks(), **kwargs)
    assert fingerprint(root) == before
    return dest, json.loads(report.read_text())


def partial(tmp):
    values = list(tmp.glob('.plain.*.partial'))
    assert len(values) == 1
    return values[0]


def fail_once(root, tmp, monkeypatch):
    old = chunks._write_root
    def fail(*args):
        raise RuntimeError('injected interruption before ROOT write')
    with monkeypatch.context() as m:
        m.setattr(chunks, '_write_root', fail)
        with pytest.raises(rp.RestoreError, match='injected interruption'):
            run(root,tmp)
    assert chunks._write_root is old
    return partial(tmp)


def test_plain_inventory_and_separate_source_context(tmp_path):
    root=package(tmp_path)
    put(root/'data/a.csv','a,b\n1,2\n')
    dest, report=run(root,tmp_path)
    assert report['status']=='completed'
    assert (dest/'source_package/metadata/title.json').exists()
    rows=[json.loads(x) for x in (dest/'reports/restore/plain_manifest.jsonl').read_text().splitlines()]
    assert rows==[{'path':'data/a.csv','size':8,'sha256':hashlib.sha256(b'a,b\n1,2\n').hexdigest()}]


@pytest.mark.parametrize('prefix',['','Measurement/','ROOT1/Measurement/'])
def test_measurement_archive_conventions(tmp_path,prefix):
    root=package(tmp_path)
    make_tar(root/'data/ROOT1/Measurement.tar',{prefix+'image.tif':b'opaque unchunked TIFF'})
    dest,_=run(root,tmp_path)
    assert (dest/'data/ROOT1/Measurement/image.tif').exists()
    assert (root/'data/ROOT1/Measurement.tar').exists()
    assert not list((dest/'data').rglob('*.tar'))


def test_measurement_tar_chunkstore_correct_anchor(tmp_path):
    root=package(tmp_path)
    store,row,_,_=root_store(root)
    folder=root/'data/ROOT1/_chunkstores'
    members={'_chunkstores/'+p.relative_to(folder).as_posix():p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    make_tar(root/'data/ROOT1/Measurement.tar',members)
    shutil.rmtree(folder)
    dest,report=run(root,tmp_path)
    assert read_hash(dest/'data/ROOT1/Measurement'/row['rel_path'])==row['pixel_hash']
    assert report['chunks']['root_pixel_hash_verified']==1
    assert not list((dest/'data').rglob('*chunkstore*'))


@pytest.mark.skipif(not shutil.which('zstd'),reason='zstd executable unavailable')
def test_zstd_wrappers_and_native_fc_tar_preserved(tmp_path):
    root=package(tmp_path)
    make_tar(root/'data/FC1/Measurement.tar.zst',{'Measurement/x_FcTar.tar':b'native acquisition tar'},zstd=True)
    make_tar(root/'data/TrayProfiles.tar.zst',{'TrayProfiles/a.csv':b'a,b'},zstd=True)
    dest,_=run(root,tmp_path)
    assert (dest/'data/FC1/Measurement/x_FcTar.tar').read_bytes()==b'native acquisition tar'
    assert not list((dest/'data').rglob('*.tar.zst'))


@pytest.mark.parametrize('compressor',['zlib','zstd'])
@pytest.mark.parametrize('prefilter',['none','shuffle','delta','delta+shuffle'])
def test_root_real_arrays_and_filters(tmp_path,compressor,prefilter):
    if compressor=='zstd' and not shutil.which('zstd'):
        pytest.skip('zstd unavailable')
    root=package(tmp_path)
    _,row,_,arr=root_store(root,compressor=compressor,prefilter=prefilter)
    dest,report=run(root,tmp_path)
    out=dest/'data/ROOT1/Measurement'/row['rel_path']
    assert np.array_equal(tifffile.imread(out),arr[0])
    assert report['chunks']['root_pixel_hash_verified']==1


@pytest.mark.parametrize('rows',[1,13,256,700])
def test_canonical_multiband_hash_not_chunk_interleaving(tmp_path,rows):
    root=package(tmp_path)
    _,row,_,arr=root_store(root,shape=(3,513,7),rows=rows)
    dest,_=run(root,tmp_path)
    assert read_hash(dest/'data/ROOT1/Measurement'/row['rel_path'])==pixels_hash(arr)


def test_equal_pixels_different_tiff_bytes_is_valid(tmp_path):
    root=package(tmp_path)
    _,row,_,arr=root_store(root)
    original=tmp_path/'original.tif'
    tifffile.imwrite(original,arr[0],byteorder='>',metadata={'original_container':True})
    dest,_=run(root,tmp_path)
    restored=dest/'data/ROOT1/Measurement'/row['rel_path']
    assert rp._sha256(restored)!=rp._sha256(original)
    assert read_hash(restored)==read_hash(original)==row['pixel_hash']


def test_user_exact_manifest_schema(tmp_path):
    root=package(tmp_path)
    _,row,manifest,_=root_store(root)
    manifest['pixel_hash']='00a03afd90b2f1b40c0400dcea5977a734eb5feac1e4ec7d4824df9b60872f22'
    manifest['meta'].update(width=4112,height=3006)
    manifest.update(chunk_rows=256,chunk_count=12,chunk_compressor='zstd')
    row.update(pixel_hash=manifest['pixel_hash'],width=4112,height=3006)
    chunks._root_manifest(row,manifest,Path('user-example/manifest.json'))


@pytest.mark.parametrize('mutation',['version','hash','dimensions','dtype','chunk_count','endian'])
def test_root_manifest_disagreement_rejected(tmp_path,mutation):
    root=package(tmp_path)
    store,row,manifest,_=root_store(root)
    if mutation=='version': manifest['version']=99
    if mutation=='hash': manifest['pixel_hash']='f'*64
    if mutation=='dimensions': manifest['meta']['width']+=1
    if mutation=='dtype': manifest['meta']['dtype_str']='int16'
    if mutation=='chunk_count': manifest['chunk_count']+=1
    if mutation=='endian': manifest['storage_endian']='>'
    put(store/'o'/row['pixel_hash']/'manifest.json',json.dumps(manifest))
    with pytest.raises(rp.RestoreError): run(root,tmp_path)
    assert (partial(tmp_path)/'data/ROOT1/_chunkstores').exists()


def test_pixel_mismatch_keeps_store_and_no_publication(tmp_path,monkeypatch):
    root=package(tmp_path); root_store(root)
    def corrupt(path,obj):
        root_writer(path,obj)
        arr=tifffile.imread(path); arr[0,0]^=1
        tifffile.imwrite(path,arr)
    h=hooks(); h.root_writer=corrupt
    before=fingerprint(root)
    with pytest.raises(rp.RestoreError,match='pixel hash mismatch'):
        rp.restore_plain_dataset(root,tmp_path/'plain',backends=h,verbose=0)
    assert fingerprint(root)==before
    assert not (tmp_path/'plain').exists()
    assert (partial(tmp_path)/'data/ROOT1/_chunkstores').exists()


@pytest.mark.parametrize('compressor',['zlib','zstd'])
@pytest.mark.parametrize('prefilter',['none','shuffle','delta','delta+shuffle'])
def test_binary_real_filters_and_exact_bytes(tmp_path,compressor,prefilter):
    if compressor == 'zstd':
        pytest.importorskip('zstandard', reason='Python zstandard dependency unavailable')
    if compressor=='zstd' and not shutil.which('zstd'): pytest.skip('zstd unavailable')
    root=package(tmp_path)
    _,_,target,payload=binary_store(root,compressor=compressor,prefilter=prefilter)
    dest,report=run(root,tmp_path)
    assert (dest/'data'/target).read_bytes()==payload
    assert report['chunks']['binary_sha256_verified']==1
    assert not list((dest/'data').rglob('*chunkstore*'))


@pytest.mark.parametrize('filename,payload',[('notes.txt',b'notes'),('sample.hdr',b'header'),('x_FcTar.tar',b'native'),('empty.bin',b'')])
def test_binary_all_indexed_extensions_and_empty_files(tmp_path,filename,payload):
    root=package(tmp_path)
    _,_,target,_=binary_store(root,sensor='VNIR',source_name='Measurement',filename=filename,payload=payload,prefilter='none')
    dest,_=run(root,tmp_path)
    assert (dest/'data'/target).read_bytes()==payload


def test_fc_plural_name_and_windows_producer_path(tmp_path):
    root=package(tmp_path)
    _,_,target,payload=binary_store(root,source_name='ParametersImages',windows_report=True)
    dest,_=run(root,tmp_path)
    assert (dest/'data'/target).read_bytes()==payload


def test_fc_packaged_chunkstore_is_detected(tmp_path):
    root=package(tmp_path)
    store,_,target,payload=binary_store(root)
    members={store.name+'/'+p.relative_to(store).as_posix():p.read_bytes() for p in store.rglob('*') if p.is_file()}
    make_tar(store.with_suffix('.tar'),members)
    shutil.rmtree(store)
    dest,report=run(root,tmp_path)
    assert report['chunks']['binary_sha256_verified']==1
    assert (dest/'data'/target).read_bytes()==payload


def test_corrupt_binary_compressed_object_stops_cleanup(tmp_path):
    root=package(tmp_path); store,row,_,_=binary_store(root)
    obj=store/'objects'/row['chunks'][0]['object']
    data=bytearray(obj.read_bytes()); data[-1]^=1; obj.write_bytes(data)
    with pytest.raises(rp.RestoreError,match='object hash mismatch'):
        run(root,tmp_path)
    assert (partial(tmp_path)/'data'/store.relative_to(root/'data')).exists()


def test_missing_binary_object_stops_cleanup(tmp_path):
    root=package(tmp_path); store,row,_,_=binary_store(root)
    (store/'objects'/row['chunks'][0]['object']).unlink()
    with pytest.raises(rp.RestoreError): run(root,tmp_path)
    assert not (tmp_path/'plain').exists()


def test_upstream_dedup_map_without_full_backend_copy(tmp_path,monkeypatch):
    root=package(tmp_path)
    put(root/'data/a.csv',b'same')
    put(root/'reports/dedup/dedup_map.tsv','removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n'
        +f'b.csv\ta.csv\t4\t{hashlib.sha256(b"same").hexdigest()}\n')
    def forbidden(*a,**k): raise AssertionError('full-tree dedup backend must not run')
    h=hooks();h.dedup=forbidden
    report=rp.restore_plain_dataset(root,tmp_path/'plain',backends=h,verbose=0)
    assert (tmp_path/'plain/data/b.csv').read_bytes()==b'same'
    assert json.loads(report.read_text())['dedup']['new_files']==1


def test_dedup_missing_chunk_before_root_decode(tmp_path):
    root=package(tmp_path);store,row,_,_=root_store(root)
    chunk=store/'o'/row['pixel_hash']/'chunk_000000.bin'
    data=chunk.read_bytes();canonical=put(root/'data/canonical.bin',data);chunk.unlink()
    rel=chunk.relative_to(root/'data').as_posix()
    put(root/'reports/dedup/dedup_map.tsv','removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n'
        +f'{rel}\tcanonical.bin\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\n')
    dest,report=run(root,tmp_path)
    assert report['chunks']['root_pixel_hash_verified']==1


def test_resume_no_recopy_and_no_redecode_verified_fc(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    _,_,target,payload=binary_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    stamp=(stage/'data'/target).stat().st_mtime_ns
    def forbidden(*a,**k): raise AssertionError('completed work repeated')
    monkeypatch.setattr(rp,'_copy_package',forbidden)
    monkeypatch.setattr(chunks,'_binary_blocks',forbidden)
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert (dest/'data'/target).read_bytes()==payload
    assert (dest/'data'/target).stat().st_mtime_ns==stamp
    assert report['chunks']['reused_files']==1
    assert report['chunks']['created_files']==1
    assert not stage.exists()


def test_resume_repairs_corrupt_existing_root(tmp_path,monkeypatch):
    root=package(tmp_path);_,row,_,_=root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    target=put(stage/'data/ROOT1/Measurement'/row['rel_path'],b'partial broken TIFF')
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert report['chunks']['repaired_files']==1
    assert read_hash(dest/'data/ROOT1/Measurement'/row['rel_path'])==row['pixel_hash']


def test_resume_rechecks_binary_hash_not_only_existence(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    _,_,target,payload=binary_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    path=stage/'data'/target
    b=bytearray(path.read_bytes());b[0]^=1;path.write_bytes(b)
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert (dest/'data'/target).read_bytes()==payload
    assert report['chunks']['repaired_files']==1


def test_resume_opt_out_of_repair(tmp_path,monkeypatch):
    root=package(tmp_path);_,row,_,_=root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    put(stage/'data/ROOT1/Measurement'/row['rel_path'],b'bad')
    with pytest.raises(rp.RestoreError):
        run(root,tmp_path,resume_staging=stage,repair_existing=False)
    assert (stage/'data/ROOT1/_chunkstores').exists()


def test_legacy_error_adoption_and_wrong_measurement_nesting(tmp_path,monkeypatch):
    root=package(tmp_path);_,row,_,_=root_store(root)
    stage=tmp_path/'.plain.legacy.partial';shutil.copytree(root,stage)
    (stage/'data/ROOT1/Measurement').mkdir()
    (stage/'data/ROOT1/_chunkstores').rename(stage/'data/ROOT1/Measurement/_chunkstores')
    legacy={'schema':'psi-plain-restore/1','source':str(root),'destination':str(tmp_path/'plain'),
            'status':'failed','archives':[],'dedup':{'detected':False},'error':'Unrecognized chunk-index record'}
    put(stage/'RESTORE_FAILED.json',json.dumps(legacy))
    put(stage/'.restore-audit/restore.json',json.dumps(legacy))
    def forbidden(*a,**k):raise AssertionError('legacy copy repeated')
    monkeypatch.setattr(rp,'_copy_package',forbidden)
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert report['layout_repairs']
    assert 'legacy_resume_note' in report
    assert 'error' not in report
    assert not (dest/'RESTORE_FAILED.json').exists()
    assert read_hash(dest/'data/ROOT1/Measurement'/row['rel_path'])==row['pixel_hash']


def test_changed_source_refused_before_resume_mutation(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    put(root/'data/changed.txt','new file')
    before=fingerprint(stage)
    with pytest.raises(rp.RestoreError,match='Source package changed'):
        run(root,tmp_path,resume_staging=stage)
    assert fingerprint(stage)==before


def test_wrong_source_identity_refused(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    other=tmp_path/'other';shutil.copytree(root,other)
    with pytest.raises(rp.RestoreError,match='identity'):
        rp.restore_plain_dataset(other,tmp_path/'plain',resume_staging=stage,backends=hooks(),verbose=0)


def test_unmanaged_staging_refused(tmp_path):
    root=package(tmp_path);stage=tmp_path/'.plain.random.partial';stage.mkdir()
    with pytest.raises(rp.RestoreError,match='requires state.json'):
        run(root,tmp_path,resume_staging=stage)


def test_resume_after_stores_removed_before_publish(tmp_path,monkeypatch):
    root=package(tmp_path);_,row,_,_=root_store(root);_,_,target,payload=binary_store(root)
    def fail(*a,**k): raise RuntimeError('publish interruption')
    with monkeypatch.context() as m:
        m.setattr(rp,'_finalize_plain',fail)
        with pytest.raises(rp.RestoreError,match='publish interruption'):run(root,tmp_path)
    stage=partial(tmp_path)
    assert not list((stage/'data').rglob('*chunkstore*'))
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert report['chunks']['reused_files']==2
    assert (dest/'data'/target).read_bytes()==payload


def test_resume_after_context_moved_and_audit_relocated(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    old=Path.rename
    def fail_publish(self,target):
        if self.name.endswith('.partial') and Path(target)==tmp_path/'plain':
            raise OSError('publish rename failure')
        return old(self,target)
    with monkeypatch.context() as m:
        m.setattr(Path,'rename',fail_publish)
        with pytest.raises(rp.RestoreError,match='publish rename failure'):run(root,tmp_path)
    stage=partial(tmp_path)
    assert (stage/'reports/restore/state.json').exists()
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert report['status']=='completed'
    assert (dest/'source_package/metadata/title.json').exists()


def test_incomplete_copy_resume_reuses_complete_files(tmp_path,monkeypatch):
    root=package(tmp_path);put(root/'data/a.txt','A');put(root/'data/b.txt','B')
    original=rp._copy_atomic
    def interrupt(src,dst):
        if src.name=='b.txt': raise RuntimeError('copy interrupted')
        original(src,dst)
    with monkeypatch.context() as m:
        m.setattr(rp,'_copy_atomic',interrupt)
        with pytest.raises(rp.RestoreError,match='copy interrupted'):run(root,tmp_path)
    stage=partial(tmp_path)
    stamp=(stage/'data/a.txt').stat().st_mtime_ns
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert (dest/'data/a.txt').stat().st_mtime_ns==stamp
    assert report['copy']['reused_files_this_attempt']>=1


@pytest.mark.parametrize('path',['../escape.tif','C:/escape.tif','/absolute.tif','..\\escape.tif'])
def test_unsafe_root_index_paths_rejected(tmp_path,path):
    root=package(tmp_path);store,row,_,_=root_store(root)
    row['rel_path']=path;put(store/'index.jsonl',json.dumps(row)+'\n')
    with pytest.raises(rp.RestoreError):run(root,tmp_path)


def test_archive_traversal_rejected(tmp_path):
    root=package(tmp_path)
    make_tar(root/'data/ROOT1/Measurement.tar',{'../../escape':b'bad'})
    with pytest.raises(rp.RestoreError):run(root,tmp_path)
    assert not (tmp_path/'escape').exists()


def test_source_output_nesting_and_existing_destination_rejected(tmp_path):
    root=package(tmp_path)
    with pytest.raises(rp.RestoreError,match='disjoint'):
        rp.restore_plain_dataset(root,root/'out')
    (tmp_path/'plain').mkdir()
    with pytest.raises(rp.RestoreError,match='already exists'):run(root,tmp_path)


def test_symlink_source_rejected(tmp_path):
    root=package(tmp_path);put(root/'data/a.txt','a')
    try:(root/'data/link').symlink_to(root/'data/a.txt')
    except (OSError,NotImplementedError):pytest.skip('symlinks unavailable')
    with pytest.raises(rp.RestoreError,match='Symlinks'):run(root,tmp_path)


def test_duplicate_index_rows_accepted_but_conflicts_rejected(tmp_path):
    root=package(tmp_path);store,row,_,_=root_store(root)
    second=dict(row,created_utc='later')
    put(store/'index.jsonl',json.dumps(row)+'\n'+json.dumps(second)+'\n')
    plan=chunks.build_plan(root/'data')
    assert len(plan['entries'])==1
    second['width']+=1
    put(store/'index.jsonl',json.dumps(row)+'\n'+json.dumps(second)+'\n')
    with pytest.raises(rp.RestoreError):chunks.build_plan(root/'data')


def test_truncated_verification_journal_last_line_repaired(tmp_path):
    path=put(tmp_path/'verified.jsonl','{"target":"a","kind":"binary"}\n{"incom')
    assert chunks._load_verified(path)['a']['kind']=='binary'
    assert path.read_text().endswith('\n')


def test_bad_complete_journal_line_rejected(tmp_path):
    path=put(tmp_path/'verified.jsonl','not-json\n')
    with pytest.raises(rp.RestoreError):chunks._load_verified(path)


def test_cli_resume_dry_run_is_read_only(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    before=fingerprint(stage)
    script=Path(rp.__file__).resolve().parents[2]/'scripts/run_restore_plain_dataset.py'
    result=subprocess.run([sys.executable,str(script),'--resume-staging',str(stage),'--dry-run'],
                          text=True,capture_output=True)
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)['resume']['schema']==rp.STATE_SCHEMA
    assert fingerprint(stage)==before


def test_interactive_candidate_discovery(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    assert rp.find_resumable_stages(root,tmp_path/'plain')==[stage]


def test_abandoned_atomic_candidates_not_published(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    put(stage/'data/ROOT1/Measurement/.restore-root-abcdefgh/image.tif',b'interrupted')
    put(stage/'data/.restore-copy-abcdefgh',b'interrupted')
    dest,report=run(root,tmp_path,resume_staging=stage)
    assert report['abandoned_temporary_items_removed']==2
    assert not list((dest/'data').rglob('.restore-*'))


def test_reserved_source_temp_name_refused(tmp_path):
    root=package(tmp_path);put(root/'data/.restore-copy-abcdefgh','do not delete')
    before=fingerprint(root)
    with pytest.raises(rp.RestoreError,match='reserved restoration-temporary'):run(root,tmp_path)
    assert fingerprint(root)==before


def test_lock_prevents_second_restore(tmp_path):
    root=package(tmp_path)
    put(tmp_path/'.plain.restore.lock','pid=1234\n')
    with pytest.raises(rp.RestoreError,match='lock exists'):run(root,tmp_path)
    assert (tmp_path/'.plain.restore.lock').exists()


def test_failure_traceback_retained(tmp_path,monkeypatch):
    root=package(tmp_path);root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    assert 'injected interruption' in (stage/'.restore-audit/last_error_traceback.txt').read_text()


@pytest.mark.skipif(not shutil.which('zstd'),reason='zstd unavailable')
def test_resume_add_explicit_wrapper_without_recopy(tmp_path,monkeypatch):
    root=package(tmp_path)
    make_tar(root/'data/custom.tar.zst',{'file.csv':b'custom'},zstd=True)
    with pytest.raises(rp.RestoreError,match='Unrecognized .tar.zst'):run(root,tmp_path)
    stage=partial(tmp_path)
    def forbidden(*a,**k):raise AssertionError('copy repeated')
    monkeypatch.setattr(rp,'_copy_package',forbidden)
    dest,_=run(root,tmp_path,resume_staging=stage,extra_archives=('custom.tar.zst',))
    assert (dest/'data/custom/file.csv').read_bytes()==b'custom'


def test_changed_staging_index_not_silently_ignored(tmp_path,monkeypatch):
    root=package(tmp_path);store,_,_,_=root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    index=stage/'data'/store.relative_to(root/'data')/'index.jsonl'
    index.write_text(index.read_text()+'\n')
    with pytest.raises(rp.RestoreError,match='index changed since'):
        run(root,tmp_path,resume_staging=stage)


def test_manifest_alone_cannot_recover_original_filenames(tmp_path):
    root=package(tmp_path);store,_,_,_=root_store(root)
    (store/'index.jsonl').unlink()
    with pytest.raises(rp.RestoreError,match='no index.jsonl mapping original filenames'):
        run(root,tmp_path)


def test_missing_root_chunk_no_prune(tmp_path):
    root=package(tmp_path);store,row,_,_=root_store(root)
    (store/'o'/row['pixel_hash']/'chunk_000000.bin').unlink()
    with pytest.raises(rp.RestoreError):run(root,tmp_path)
    assert (partial(tmp_path)/'data/ROOT1/_chunkstores').exists()


def test_dedup_windows_paths_and_header_only_map(tmp_path):
    root=package(tmp_path);put(root/'data/folder/a.csv',b'same')
    text='removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n'
    text+=f'folder\\b.csv\tfolder\\a.csv\t4\t{hashlib.sha256(b"same").hexdigest()}\n'
    put(root/'reports/dedup/dedup_map.tsv',text)
    dest,report=run(root,tmp_path)
    assert (dest/'data/folder/b.csv').read_bytes()==b'same'
    assert report['dedup']['targets']==1


def test_header_only_dedup_map_noop(tmp_path):
    root=package(tmp_path)
    put(root/'reports/dedup/dedup_map.tsv','removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n')
    _,report=run(root,tmp_path)
    assert report['dedup']['targets']==0


def test_wrong_dedup_canonical_size_refused(tmp_path):
    root=package(tmp_path);put(root/'data/a.csv',b'wrong bytes')
    put(root/'reports/dedup/dedup_map.tsv','removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n'
        +'b.csv\ta.csv\t4\t'+'a'*64+'\n')
    with pytest.raises(rp.RestoreError,match='canonical size mismatch'):run(root,tmp_path)


def test_failed_repair_preserves_existing_invalid_output(tmp_path,monkeypatch):
    root=package(tmp_path);_,row,_,_=root_store(root)
    stage=fail_once(root,tmp_path,monkeypatch)
    existing=put(stage/'data/ROOT1/Measurement'/row['rel_path'],b'preexisting invalid TIFF')
    def corrupt(path,obj):
        root_writer(path,obj)
        arr=tifffile.imread(path);arr[0,0]^=1;tifffile.imwrite(path,arr)
    h=hooks();h.root_writer=corrupt
    with pytest.raises(rp.RestoreError,match='pixel hash mismatch'):
        rp.restore_plain_dataset(root,tmp_path/'plain',resume_staging=stage,backends=h,verbose=0)
    assert existing.read_bytes()==b'preexisting invalid TIFF'
