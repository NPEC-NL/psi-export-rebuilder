"""Storage lifecycle, actual A/B/C integration, and release-metadata regressions."""
from __future__ import annotations
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
import pytest
from psi_export_rebuilder.packaging import storage
from psi_export_rebuilder.packaging import restore_plain as rp
from psi_export_rebuilder.packaging import restore_plain_chunks as chunks
from psi_export_rebuilder.backup import workflow as bw
from psi_export_rebuilder.backup.regen_tree import regen_backup_from_tree
from psi_export_rebuilder.reporting.dataset_readme import build_dataset_readme_text
from plain_restore_fixtures import package, put, fingerprint, make_tar, hooks, root_store, binary_store


def recovery(tmp, source, names=None):
    names = names or {'b1': 'a.bin'}
    xml = tmp / 'trusted_convertReport.xml'
    xml.write_text('<ConvertReport><FileConvertTable FileNumber="'+str(len(names))+'">'+
                   ''.join(f'<File local="{name}" />' for name in names)+
                   '</FileConvertTable></ConvertReport>')
    mapping = tmp / 'trusted_mapping.json'
    payload = {'entries': [{'backup_name': name, 'user_rel': rel} for name, rel in names.items()]}
    mapping.write_text(json.dumps(payload))
    if (source/'data').is_dir():
        put(source/'mapping/mapping.json',json.dumps(payload))
    return xml, mapping


def run_b(source, tmp, **kwargs):
    xml,mapping = recovery(tmp,source)
    old = fingerprint(source)
    out = tmp/'backup'
    result = bw.regenerate_product(source,xml,mapping,out,verbose=0,backends=hooks(),**kwargs)
    assert fingerprint(source)==old
    return out,json.loads(result.read_text())


def test_original_size_is_recorded_once(tmp_path):
    p=package(tmp_path);put(p/'data/a',b'123456')
    path=storage.record_original_size(p,p/'data')
    assert json.loads(path.read_text())['original_dataset_size_bytes']==6
    put(p/'data/a',b'1');storage.record_original_size(p,p/'data')
    assert json.loads(path.read_text())['original_dataset_size_bytes']==6


@pytest.mark.parametrize('marker',['_cleanup_report.json','_compression_report.json'])
def test_no_fake_original_size_after_optimization(tmp_path,marker):
    p=package(tmp_path);put(p/'data'/marker,'{}')
    assert storage.record_original_size(p,p/'data') is None
    assert 'not recorded' in storage.original_size_readme(p)


def test_dataset_readme_has_size_and_restore_link_only_archive(tmp_path):
    p=package(tmp_path);put(p/'data/a',b'123456')
    storage.record_original_size(p,p/'data')
    put(p/'reports/run_generate_output_product.json','{}')
    text=build_dataset_readme_text(p)
    assert text.index('Release profile') < text.index('[Script C]') < text.index('Dataset at a glance')
    assert '6 bytes' in text and 'psi-original-dataset-size-bytes: 6' in text
    put(p/'README.md',text)
    assert storage.read_original_size(p)==(6,'README.md')
    put(p/'reports/run_generate_datarepo_directory.json','{}')
    assert '[Script C]' not in build_dataset_readme_text(p)


@pytest.mark.parametrize('prefixed',[True,False])
def test_original_size_from_bundled_reports(tmp_path,prefixed):
    p=tmp_path/'zips';p.mkdir()
    with zipfile.ZipFile(p/'reports.zip','w') as z:
        z.writestr(('reports/' if prefixed else '')+'dataset_size.json',json.dumps(
            {'schema':storage.SIZE_SCHEMA,'original_dataset_size_bytes':12345}))
    assert storage.read_original_size(p)[0]==12345


def test_space_uses_reference_and_destination_volume(tmp_path,monkeypatch):
    p=package(tmp_path);make_tar(p/'data/ROOT1/Measurement.tar',{'Measurement/a.tif':b'abc'})
    put(p/'README.md','## Dataset at a glance\n<!-- psi-original-dataset-size-bytes: 123456 -->')
    seen=[]
    def usage(path):
        seen.append(path);return SimpleNamespace(free=10**12,total=10**12,used=0)
    monkeypatch.setattr(storage.shutil,'disk_usage',usage)
    out=tmp_path/'volume'/'subdir'/'plain'
    plan=storage.estimate_space(p,out)
    assert plan['original_dataset_size_bytes']==123456
    assert 'README' in plan['estimate_basis']
    assert plan['plain_size_low_bytes']==123456
    assert seen==[tmp_path]
    assert not (tmp_path/'volume').exists()


def test_space_fallback_is_3_to_6_times(tmp_path):
    p=package(tmp_path);make_tar(p/'data/ROOT1/Measurement.tar',{'Measurement/a.tif':b'abc'})
    plan=storage.estimate_space(p,tmp_path/'plain')
    assert plan['plain_size_low_bytes']==3*plan['stored_product_bytes']
    assert plan['plain_size_high_bytes']==6*plan['stored_product_bytes']
    assert plan['estimated_peak_new_bytes'] > plan['plain_size_high_bytes']


def test_plain_space_is_measured_and_keep_costs_more(tmp_path):
    p=package(tmp_path);put(p/'data/a.bin',b'x'*1000)
    plain=storage.estimate_space(p,tmp_path/'out',task='backup')
    kept=storage.estimate_space(p,tmp_path/'out',task='backup',keep_prepared=True)
    assert plain['plain_size_low_bytes']==1000
    assert kept['estimated_peak_new_bytes']>plain['estimated_peak_new_bytes']


def test_low_space_stops_before_creating_stage(tmp_path,monkeypatch):
    p=package(tmp_path);put(p/'data/a.bin',b'abc');old=fingerprint(p)
    monkeypatch.setattr(storage.shutil,'disk_usage',lambda p:SimpleNamespace(free=0,total=0,used=0))
    with pytest.raises(ValueError,match='free space'):
        rp.restore_plain_dataset(p,tmp_path/'plain',verbose=0)
    assert fingerprint(p)==old and not list(tmp_path.glob('.plain.*'))
    rp.restore_plain_dataset(p,tmp_path/'plain',verbose=0,allow_low_space=True)
    assert (tmp_path/'plain/data/a.bin').read_bytes()==b'abc'


def test_c_keeps_inner_wrappers_only_when_requested(tmp_path):
    p=package(tmp_path);make_tar(p/'data/ROOT1/Measurement.tar',{'Measurement/a.tif':b'abc'})
    old=fingerprint(p)
    for name,keep in [('plain',False),('retained',True)]:
        out=tmp_path/name
        rp.restore_plain_dataset(p,out,keep_intermediates=keep,verbose=0)
        assert (out/'data/ROOT1/Measurement/a.tif').read_bytes()==b'abc'
        assert (out/'storage_intermediates/archives/ROOT1/Measurement.tar').exists()==keep
        assert not (out/'data/ROOT1/Measurement.tar').exists()
        assert not list(tmp_path.glob('.'+name+'.*.partial'))
    assert fingerprint(p)==old


def test_c_keeps_verified_stores_outside_plain_data(tmp_path):
    p=package(tmp_path);root_store(p)
    rp.restore_plain_dataset(p,tmp_path/'plain',keep_intermediates=True,verbose=0,backends=hooks())
    assert not list((tmp_path/'plain/data').rglob('*chunkstore*'))
    assert list((tmp_path/'plain/storage_intermediates/chunkstores').rglob('index.jsonl'))


def test_c_discard_failed_stage_only_own(tmp_path,monkeypatch):
    p=package(tmp_path);root_store(p);other=tmp_path/'.unrelated.partial';other.mkdir()
    monkeypatch.setattr(chunks,'_write_root',lambda *a: (_ for _ in ()).throw(RuntimeError('bad decoder')))
    with pytest.raises(rp.RestoreError,match='removed'):
        rp.restore_plain_dataset(p,tmp_path/'plain',discard_on_failure=True,verbose=0,backends=hooks())
    assert other.exists() and not list(tmp_path.glob('.plain.*.partial'))


def test_c_resume_retention_setting_must_match(tmp_path,monkeypatch):
    p=package(tmp_path);root_store(p)
    with monkeypatch.context() as m:
        m.setattr(chunks,'_write_root',lambda *a: (_ for _ in ()).throw(RuntimeError('interrupted')))
        with pytest.raises(rp.RestoreError):
            rp.restore_plain_dataset(p,tmp_path/'plain',keep_intermediates=True,verbose=0,backends=hooks())
    partial=next(tmp_path.glob('.plain.*.partial'))
    with pytest.raises(rp.RestoreError,match='keep_intermediates'):
        rp.restore_plain_dataset(p,tmp_path/'plain',resume_staging=partial,keep_intermediates=False,verbose=0)
    rp.restore_plain_dataset(p,tmp_path/'plain',resume_staging=partial,verbose=0,backends=hooks())
    assert (tmp_path/'plain/storage_intermediates').exists()


@pytest.mark.skipif(os.name=='nt',reason='POSIX umask contract; Windows inherited ACLs require native testing')
def test_normal_stage_obeys_creation_policy(tmp_path):
    old=os.umask(0o022)
    try:
        stage=storage.normal_stage(tmp_path/'out')
    finally:
        os.umask(old)
    assert stat.S_IMODE(stage.stat().st_mode)==0o755


def test_b_reads_plain_without_preparation(tmp_path,monkeypatch):
    p=package(tmp_path);put(p/'data/a.bin',b'payload')
    monkeypatch.setattr(bw,'restore_plain_dataset',lambda *a,**kw: pytest.fail('Unexpected full data copy'))
    out,report=run_b(p,tmp_path)
    assert (out/'BackupedFiles/b1').read_bytes()==b'payload'
    assert report['materialization_mode']=='copy'
    assert not (out/'_prepared').exists()
    assert not list(tmp_path.glob('*for_regeneration'))
    assert not list(tmp_path.glob('.backup.*.partial'))


def test_b_bundled_uses_one_restore_and_moves_owned_files(tmp_path,monkeypatch):
    p=package(tmp_path);put(p/'data/a.bin',b'payload')
    xml,mapping=recovery(tmp_path,p)
    for directory in list(p.iterdir()):
        if directory.is_dir():
            with zipfile.ZipFile(p/(directory.name+'.zip'),'w') as z:
                for f in directory.rglob('*'):
                    if f.is_file(): z.write(f,directory.name+'/'+f.relative_to(directory).as_posix())
            shutil.rmtree(directory)
    old=fingerprint(p); calls=[]; original=bw.restore_plain_dataset
    def tracked(*a,**kw): calls.append(a);return original(*a,**kw)
    monkeypatch.setattr(bw,'restore_plain_dataset',tracked)
    result=bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0,backends=hooks())
    report=json.loads(result.read_text())
    assert len(calls)==1 and report['materialization_mode']=='move'
    assert report['temporary_preparation_removed']
    assert (tmp_path/'backup/BackupedFiles/b1').read_bytes()==b'payload'
    assert not (tmp_path/'backup/_prepared').exists()
    assert fingerprint(p)==old


def test_b_can_explicitly_keep_plain_as_second_output(tmp_path):
    p=package(tmp_path);put(p/'data/a.bin',b'payload')
    out,report=run_b(p,tmp_path,keep_prepared=True)
    kept=tmp_path/'backup_plain'
    assert (kept/'data/a.bin').read_bytes()==b'payload'
    assert report['retained_plain_product']==str(kept)
    assert report['materialization_mode']=='copy'
    assert not (out/'_prepared').exists()
    if os.name!='nt':
        assert (kept/'data/a.bin').stat().st_ino != (out/'BackupedFiles/b1').stat().st_ino


def test_b_raw_export_direct(tmp_path):
    p=tmp_path/'raw';put(p/'ROOT1/Measurement/a.tif',b'pixels')
    xml,mapping=recovery(tmp_path,p,{'b1':'ROOT1/Measurement/a.tif'})
    old=fingerprint(p)
    result=bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert json.loads(result.read_text())['input_layout']=='raw-export'
    assert (tmp_path/'backup/BackupedFiles/b1').read_bytes()==b'pixels'
    assert fingerprint(p)==old


def test_b_c_plain_source_is_read_only_and_historical_dedup_not_replayed(tmp_path):
    p=package(tmp_path);put(p/'data/a.bin',b'payload')
    xml,mapping=recovery(tmp_path,p)
    plain=tmp_path/'plain'
    rp.restore_plain_dataset(p,plain,verbose=0)
    put(plain/'source_package/reports/dedup/dedup_map.tsv','historical nonsense')
    old=fingerprint(plain)
    report=bw.regenerate_product(plain,xml,mapping,tmp_path/'backup',verbose=0)
    assert json.loads(report.read_text())['input_layout']=='plain-restored'
    assert fingerprint(plain)==old


def test_b_never_deletes_user_supplied_prepared_product(tmp_path):
    p=package(tmp_path);put(p/'data/a.bin',b'payload');xml,mapping=recovery(tmp_path,p)
    prepared=tmp_path/'user_for_regeneration'
    rp.restore_plain_dataset(p,prepared,context_layout='product',verbose=0)
    old=fingerprint(prepared)
    bw.regenerate_product(prepared,xml,mapping,tmp_path/'backup',verbose=0)
    assert fingerprint(prepared)==old


def test_b_missing_sources_fail_without_publication(tmp_path):
    p=package(tmp_path);xml,mapping=recovery(tmp_path,p)
    with pytest.raises(rp.RestoreError,match='cannot be complete'):
        bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert not (tmp_path/'backup').exists()
    assert len(list(tmp_path.glob('.backup.*.partial')))==1


def test_b_discard_failure_does_not_remove_source(tmp_path):
    p=package(tmp_path);xml,mapping=recovery(tmp_path,p);old=fingerprint(p)
    with pytest.raises(rp.RestoreError,match='removed'):
        bw.regenerate_product(p,xml,mapping,tmp_path/'backup',discard_on_failure=True,verbose=0)
    assert fingerprint(p)==old and not list(tmp_path.glob('.backup.*.partial'))


def test_b_trusted_mapping_mismatch_rejected_before_copy(tmp_path):
    p=package(tmp_path);put(p/'data/a.bin',b'p');xml,mapping=recovery(tmp_path,p)
    mapping.write_text('{"entries":[]}')
    with pytest.raises(rp.RestoreError,match='differs'):
        bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert not list(tmp_path.glob('.backup.*'))


def test_b_low_space_stops_before_writes(tmp_path,monkeypatch):
    p=package(tmp_path);put(p/'data/a.bin',b'abc');xml,mapping=recovery(tmp_path,p)
    monkeypatch.setattr(storage.shutil,'disk_usage',lambda p:SimpleNamespace(free=0,total=0,used=0))
    with pytest.raises(ValueError,match='free space'):
        bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert not list(tmp_path.glob('.backup.*'))


def test_b_interrupted_consuming_materialization_resumes_without_recopied_product(tmp_path,monkeypatch):
    p=package(tmp_path)
    # Force a preparation by packaging two files. Their final moves are tracked.
    make_tar(p/'data/ROOT1/Measurement.tar',{'Measurement/a.tif':b'a','Measurement/b.tif':b'b'})
    xml,mapping=recovery(tmp_path,p,{'b1':'ROOT1/Measurement/a.tif','b2':'ROOT1/Measurement/b.tif'})
    real_replace=os.replace
    def fail_second(src,dst):
        if Path(dst).parent.name=='BackupedFiles' and Path(dst).name=='b2':
            raise OSError('injected move interruption')
        return real_replace(src,dst)
    with monkeypatch.context() as m:
        m.setattr(os,'replace',fail_second)
        with pytest.raises(rp.RestoreError,match='injected move'):
            bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    stage=next(tmp_path.glob('.backup.*.partial'))
    assert (stage/'BackupedFiles/b1').read_bytes()==b'a'
    assert not (stage/'_prepared/data/ROOT1/Measurement/a.tif').exists()
    monkeypatch.setattr(bw,'restore_plain_dataset',lambda *a,**kw:pytest.fail('Do not re-copy restored input'))
    bw.regenerate_product(p,xml,mapping,tmp_path/'backup',resume_staging=stage,verbose=0)
    assert (tmp_path/'backup/BackupedFiles/b2').read_bytes()==b'b'
    assert not stage.exists() and not (tmp_path/'backup/_prepared').exists()


def test_consuming_duplicate_mapping_makes_independent_files(tmp_path):
    p=tmp_path/'data';put(p/'a.bin',b'payload')
    xml,mapping=recovery(tmp_path,p,{'one':'a.bin','two':'a.bin'})
    out=tmp_path/'backup'
    regen_backup_from_tree(convert_report_xml=xml,source_tree_root=p,mapping_json=mapping,
                           out_backup_root=out,link_mode='move',consume_source=True,strict=True)
    assert not (p/'a.bin').exists()
    assert (out/'BackupedFiles/one').read_bytes()==(out/'BackupedFiles/two').read_bytes()==b'payload'
    if os.name!='nt':
        assert (out/'BackupedFiles/one').stat().st_ino != (out/'BackupedFiles/two').stat().st_ino


def test_move_requires_explicit_consumption(tmp_path):
    p=tmp_path/'data';put(p/'a.bin',b'p');xml,mapping=recovery(tmp_path,p)
    with pytest.raises(ValueError,match='consume_source'):
        regen_backup_from_tree(convert_report_xml=xml,source_tree_root=p,mapping_json=mapping,
                               out_backup_root=tmp_path/'backup',link_mode='move')
    assert (p/'a.bin').exists()


@pytest.mark.parametrize('bad',['../escape','C:/escape','/absolute','nested/name'])
def test_bad_backup_name_rejected_before_writes(tmp_path,bad):
    p=package(tmp_path);put(p/'data/a.bin',b'p');xml,mapping=recovery(tmp_path,p,{bad:'a.bin'})
    with pytest.raises((ValueError,rp.RestoreError)):
        bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert not list(tmp_path.glob('.backup.*'))


def test_cli_has_no_permission_repair_or_installer_dependency():
    root=Path(__file__).resolve().parents[1]
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
    for script in ('run_restore_plain_dataset.py','run_regenerate_internal_backup.py'):
        run=subprocess.run([sys.executable,str(root/'scripts'/script),'--help'],capture_output=True,text=True,env=env)
        assert run.returncode==0 and '--allow-low-space' in run.stdout
        assert 'fix-output-permissions' not in run.stdout
    assert not (root/'scripts/install_product_restore_updates.py').exists()


def test_consistent_release_version():
    root=Path(__file__).resolve().parents[1]
    from psi_export_rebuilder import __version__
    assert __version__=='0.1.1' and (root/'VERSION').read_text().strip()==__version__
    assert 'version = "0.1.1"' in (root/'pyproject.toml').read_text()
    assert 'version: "0.1.1"' in (root/'CITATION.cff').read_text()
    assert '5ae9742' not in (root/'CITATION.cff').read_text()


def test_recorded_jxl_replacement_uses_existing_decoder_and_hash(tmp_path,monkeypatch):
    from PIL import Image
    from psi_export_rebuilder.transforms import png_to_jxl
    p=package(tmp_path)
    original=tmp_path/'original.png'
    Image.new('RGB',(3,4),(10,20,30)).save(original)
    payload=b'encoded fixture; external decoder is injected'
    put(p/'data/ROOT1/Measurement/a.jxl',payload)
    event={'ok':True,'remove_png_after_conversion':True,
           'input_png':'ROOT1/Measurement/a.png','output_jxl':'ROOT1/Measurement/a.jxl',
           'input_png_pixel_sha256':png_to_jxl.pillow_pixel_sha256(original),
           'output_jxl_sha256':hashlib.sha256(payload).hexdigest()}
    put(p/'transform/jxl/png_to_jxl_datarepo_events.jsonl',json.dumps(event)+'\n')
    put(p/'transform/jxl/png_to_jxl_datarepo_report.json','{"removed_original_png":1}')
    calls=[]
    def decode(tool,jxl,out):
        calls.append((jxl,out));shutil.copy2(original,out)
    monkeypatch.setattr(png_to_jxl,'decode',decode)
    xml,mapping=recovery(tmp_path,p,{'b1':'ROOT1/Measurement/a.png'})
    before=fingerprint(p)
    report=bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert len(calls)==1 and json.loads(report.read_text())['materialization_mode']=='move'
    assert png_to_jxl.pillow_pixel_sha256(tmp_path/'backup/BackupedFiles/b1')==event['input_png_pixel_sha256']
    assert fingerprint(p)==before


def test_unrecorded_jxl_replacement_missing_events_fails(tmp_path):
    p=package(tmp_path)
    put(p/'data/ROOT1/Measurement/a.jxl',b'jxl')
    put(p/'transform/jxl/png_to_jxl_datarepo_report.json','{"removed_original_png":1}')
    with pytest.raises(rp.RestoreError,match='event'):
        rp.restore_plain_dataset(p,tmp_path/'plain',verbose=0)


def test_b_handles_extra_recovery_records_without_editing_source(tmp_path):
    p=package(tmp_path);put(p/'data/a.bin',b'a');put(p/'ExtraForReconstruct/BackupedFiles/b2',b'extra')
    xml,mapping=recovery(tmp_path,p,{'b1':'a.bin','b2':'missing-from-selected-data'})
    old=fingerprint(p)
    bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    assert (tmp_path/'backup/BackupedFiles/b2').read_bytes()==b'extra'
    assert fingerprint(p)==old


def test_b_failed_final_publish_can_resume(tmp_path,monkeypatch):
    p=package(tmp_path);put(p/'data/a.bin',b'a');xml,mapping=recovery(tmp_path,p)
    rename=Path.rename
    def fail_publish(self, target):
        if Path(target)==tmp_path/'backup':
            raise OSError('injected publish failure')
        return rename(self,target)
    with monkeypatch.context() as m:
        m.setattr(Path,'rename',fail_publish)
        with pytest.raises(rp.RestoreError,match='publish failure'):
            bw.regenerate_product(p,xml,mapping,tmp_path/'backup',keep_prepared=True,verbose=0)
    stage=next(tmp_path.glob('.backup.*.partial'))
    assert (tmp_path/'backup_plain/data/a.bin').exists()
    bw.regenerate_product(p,xml,mapping,tmp_path/'backup',keep_prepared=True,resume_staging=stage,verbose=0)
    assert not stage.exists() and (tmp_path/'backup/BackupedFiles/b1').exists()


def test_b_resume_rejects_changed_trusted_inputs(tmp_path,monkeypatch):
    p=package(tmp_path);put(p/'data/a.bin',b'a');xml,mapping=recovery(tmp_path,p)
    with monkeypatch.context() as m:
        m.setattr(bw,'regen_backup_from_tree',lambda **kw: (_ for _ in ()).throw(OSError('stop')))
        with pytest.raises(rp.RestoreError):
            bw.regenerate_product(p,xml,mapping,tmp_path/'backup',verbose=0)
    stage=next(tmp_path.glob('.backup.*.partial'))
    xml.write_text(xml.read_text()+'\n')
    with pytest.raises(rp.RestoreError,match='checkpoint'):
        bw.regenerate_product(p,xml,mapping,tmp_path/'backup',resume_staging=stage,verbose=0)


def test_generators_record_size_before_storage_transforms():
    root=Path(__file__).resolve().parents[1]
    a=(root/'scripts/run_generate_output_product.py').read_text()
    d=(root/'scripts/run_generate_datarepo_directory.py').read_text()
    assert a.index('record_original_size(out_root, data_root)') < a.index("cleanup_report_path = data_root")
    assert d.index('record_original_size(out_root, data_root)') < d.index("if bool(jxl_settings.get('png_jxl_enable'))")
