"""Transport ZIP regression tests: safe extraction, layout detection and resume."""
from __future__ import annotations
import json
import os
import shutil
import stat
import struct
import zipfile
from pathlib import Path
import pytest
from psi_export_rebuilder.packaging import restore_plain as rp
from psi_export_rebuilder.packaging import product_bundles as zb
from plain_restore_fixtures import package, put, fingerprint, hooks, root_store, root_writer, pixels_hash, make_tar, read_hash

def zipped(path, members, compression=zipfile.ZIP_STORED):
    path.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(path,'w',compression=compression,allowZip64=True) as z:
        for name,data in members.items():
            z.writestr(name,data)
    return path


def bundle_product(root, prefixed=True):
    for directory in list(root.iterdir()):
        if directory.is_dir():
            members={((directory.name+'/') if prefixed else '')+p.relative_to(directory).as_posix():p.read_bytes()
                     for p in directory.rglob('*') if p.is_file()}
            zipped(root/(directory.name+'.zip'),members)
            shutil.rmtree(directory)


def do_restore(root,tmp,**kwargs):
    old=fingerprint(root)
    dest=tmp/'plain'
    result=rp.restore_plain_dataset(root,dest,verbose=0,backends=hooks(),**kwargs)
    assert fingerprint(root)==old
    return dest,json.loads(result.read_text())


@pytest.mark.parametrize('prefixed',[True,False])
@pytest.mark.parametrize('compression',[zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED])
def test_zip_layout_and_real_payload(prefixed,compression,tmp_path):
    root=tmp_path/'source';root.mkdir()
    prefix='data/' if prefixed else ''
    zipped(root/'data.zip',{prefix+'ROOT1/Measurement/a.tif':b'unchunked tiff',
                            prefix+'FC1/Measurement/a_FcTar.tar':b'KEEP NATIVE',
                            prefix+'native.zip':b'KEEP NATIVE ZIP'},compression)
    zipped(root/'reports.zip',{('reports/' if prefixed else '')+'mapping.json':b'{}'},compression)
    plan=rp.inspect_product(root)
    assert plan['input_layout']['kind']=='zip-bundled'
    assert not (root/'data').exists()
    dest,report=do_restore(root,tmp_path)
    assert (dest/'data/ROOT1/Measurement/a.tif').read_bytes()==b'unchunked tiff'
    assert (dest/'data/FC1/Measurement/a_FcTar.tar').read_bytes()==b'KEEP NATIVE'
    assert (dest/'data/native.zip').read_bytes()==b'KEEP NATIVE ZIP'
    assert (dest/'source_package/reports/mapping.json').exists()
    assert report['copy']['transport_archives_not_copied']==2
    assert report['copy']['copied_files_this_attempt']==0
    assert not (dest/'source_package/data.zip').exists()


def test_zip64_member(tmp_path):
    root=tmp_path/'source';root.mkdir()
    with zipfile.ZipFile(root/'data.zip','w',allowZip64=True) as z:
        with z.open('data/a.txt','w',force_zip64=True) as h:
            h.write(b'zip64')
    dest,_=do_restore(root,tmp_path)
    assert (dest/'data/a.txt').read_bytes()==b'zip64'


def test_zip_reports_dedup_and_root_tar_roundtrip(tmp_path):
    import hashlib
    root=package(tmp_path)
    store,row,_,_=root_store(root)
    folder=root/'data/ROOT1/_chunkstores'
    members={'_chunkstores/'+p.relative_to(folder).as_posix():p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    make_tar(root/'data/ROOT1/Measurement.tar',members);shutil.rmtree(folder)
    put(root/'data/kept.csv',b'a,b\n1,2\n')
    payload=(root/'data/kept.csv').read_bytes()
    put(root/'reports/dedup/dedup_map.tsv','removed_logical_path\tcanonical_logical_path\tsize_bytes\tdigest\n'
        +f'duplicate.csv\tkept.csv\t{len(payload)}\t{hashlib.sha256(payload).hexdigest()}\n')
    bundle_product(root,False)
    dest,report=do_restore(root,tmp_path)
    assert (dest/'data/duplicate.csv').read_bytes()==payload
    assert report['dedup']['new_files']==1
    assert report['chunks']['root_pixel_hash_verified']==1
    assert read_hash(dest/'data/ROOT1/Measurement'/row['rel_path'])==row['pixel_hash']


def test_mixed_loose_and_zip_matching(tmp_path):
    root=package(tmp_path);put(root/'data/a.csv',b'a')
    zipped(root/'data.zip',{'data/a.csv':b'a','data/b.csv':b'b'})
    dest,report=do_restore(root,tmp_path)
    assert report['transport_zips'][0]['reused_files']==1
    assert (dest/'data/b.csv').read_bytes()==b'b'


def test_mixed_loose_and_zip_conflict(tmp_path):
    root=package(tmp_path);put(root/'data/a.csv',b'a')
    zipped(root/'data.zip',{'data/a.csv':b'not a'})
    old=fingerprint(root)
    with pytest.raises(rp.RestoreError,match='Conflicting loose/ZIP'):
        do_restore(root,tmp_path)
    assert fingerprint(root)==old
    assert not (tmp_path/'plain').exists()


@pytest.mark.parametrize('name',['../escape','/absolute','C:/absolute','data/../escape','data/a:ads',
                                 'data/CON.txt','data/NUL','data/end.','data/end ','data/a?.txt',
                                 'data/.restore-file-abc'])
def test_bad_zip_names_fail_preflight(tmp_path,name):
    root=tmp_path/'source';root.mkdir();zipped(root/'data.zip',{name:b'x'})
    with pytest.raises(rp.RestoreError):
        rp.inspect_product(root)
    assert not list(tmp_path.glob('.plain.*.partial'))


@pytest.mark.parametrize('members',[
    {'data/a':b'a','b':b'b'},
    {'data/A':b'a','data/a':b'b'},
    {'data/A/x':b'a','data/a/y':b'b'},
    {'data/file':b'a','data/file/child':b'b'},
])
def test_ambiguous_zip_paths(tmp_path,members):
    root=tmp_path/'source';root.mkdir();zipped(root/'data.zip',members)
    with pytest.raises(rp.RestoreError):
        rp.inspect_product(root)


def test_zip_symlink_rejected(tmp_path):
    root=tmp_path/'source';root.mkdir()
    with zipfile.ZipFile(root/'data.zip','w') as z:
        m=zipfile.ZipInfo('data/link');m.create_system=3;m.external_attr=(stat.S_IFLNK|0o777)<<16
        z.writestr(m,'../../target')
    with pytest.raises(rp.RestoreError,match='links/special'):
        rp.inspect_product(root)


def test_duplicate_zip_member_rejected(tmp_path):
    root=tmp_path/'source';root.mkdir()
    with pytest.warns(UserWarning):
        with zipfile.ZipFile(root/'data.zip','w') as z:
            z.writestr('data/a',b'a');z.writestr('data/a',b'a')
    with pytest.raises(rp.RestoreError,match='Duplicate'):
        rp.inspect_product(root)


def test_bad_crc_retains_source_and_no_published_output(tmp_path):
    root=tmp_path/'source';root.mkdir();path=zipped(root/'data.zip',{'data/a':b'1234567890'})
    with zipfile.ZipFile(path) as z:
        info=z.infolist()[0]
        header=path.read_bytes()[info.header_offset:info.header_offset+30]
        n,e=struct.unpack('<HH',header[26:30])
        at=info.header_offset+30+n+e
    contents=bytearray(path.read_bytes());contents[at]^=1;path.write_bytes(contents)
    before=fingerprint(root)
    with pytest.raises(rp.RestoreError,match='CRC'):
        do_restore(root,tmp_path)
    assert fingerprint(root)==before
    assert not (tmp_path/'plain').exists()


def test_zip_resume_does_not_recopy_or_reextract_finished_archive(tmp_path,monkeypatch):
    root=tmp_path/'source';root.mkdir()
    zipped(root/'data.zip',{'data/a.txt':b'a'})
    zipped(root/'reports.zip',{'reports/mapping.json':b'{}'})
    original=zb.extract_bundle
    def fail_reports(source,stage):
        if source.name=='reports.zip':
            raise RuntimeError('injected zip interruption')
        return original(source,stage)
    with monkeypatch.context() as m:
        m.setattr(zb,'extract_bundle',fail_reports)
        with pytest.raises(rp.RestoreError,match='zip interruption'):
            do_restore(root,tmp_path)
    stage=next(tmp_path.glob('.plain.*.partial'))
    state=rp.read_resume_info(stage)
    assert state['phases']['copied']
    assert state['completed_bundles']==['data.zip']
    seen=[]
    def observe(source,stage):
        seen.append(source.name);return original(source,stage)
    monkeypatch.setattr(zb,'extract_bundle',observe)
    monkeypatch.setattr(rp,'_copy_package',lambda *a,**k:pytest.fail('full copy repeated'))
    dest,report=do_restore(root,tmp_path,resume_staging=stage)
    assert seen==['reports.zip']
    assert (dest/'data/a.txt').exists()


def test_partial_zip_atomic_file_reuse(tmp_path,monkeypatch):
    root=tmp_path/'source';root.mkdir()
    zipped(root/'data.zip',{'data/a.txt':b'a','data/b.txt':b'b'})
    original=zipfile.ZipFile.open
    def fail_second(self,name,*args,**kwargs):
        label=name.filename if isinstance(name,zipfile.ZipInfo) else name
        if label=='data/b.txt':
            raise OSError('injected member interruption')
        return original(self,name,*args,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(zipfile.ZipFile,'open',fail_second)
        with pytest.raises(rp.RestoreError,match='member interruption'):
            do_restore(root,tmp_path)
    stage=next(tmp_path.glob('.plain.*.partial'))
    assert (stage/'data/a.txt').read_bytes()==b'a'
    dest,report=do_restore(root,tmp_path,resume_staging=stage)
    assert report['transport_zips'][0]['reused_files']==1


def test_reserved_transport_archive_fails(tmp_path):
    root=package(tmp_path);zipped(root/'.restore-audit.zip',{'x':b'x'})
    with pytest.raises(rp.RestoreError,match='Reserved'):
        rp.inspect_product(root)


def test_raw_export_normalization(tmp_path):
    source=tmp_path/'raw';put(source/'ROOT1/Measurement/a.tif',b'plain native')
    dest,report=do_restore(source,tmp_path)
    assert report['inspection']['input_layout']['kind']=='raw-export'
    assert (dest/'data/ROOT1/Measurement/a.tif').read_bytes()==b'plain native'


def test_source_context_cannot_overwrite_managed_audit(tmp_path):
    source=package(tmp_path);put(source/'data/a',b'a')
    plain=tmp_path/'restored'
    rp.restore_plain_dataset(source,plain,verbose=0,backends=hooks())
    put(plain/'source_package/.restore-audit/state.json',b'{}')
    with pytest.raises(rp.RestoreError,match='reserved normalization'):
        rp.restore_plain_dataset(plain,tmp_path/"normalized",context_layout="product",verbose=0,backends=hooks())


