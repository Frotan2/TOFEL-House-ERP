"""Isolated Frappe patch-upgrade experiment; never switch live fixture app code.

One hosted run now covers the customer's full upgrade-versus-fresh sequence on
synthetic data: previous release + seeded business data → encrypted backup →
patch upgrade → data preserved → restore that backup into a disposable
restore-named site → data returned. The restore target is disposable by
construction; production restore semantics (two approvers, pre-restore
receipt) remain untouched and unreachable from this harness.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from runtime_encryption_key import restore_key_into_config

OLD='33bf510b17afcaaa857ed38b921d8e9e50dcd232'
NEW='988e54f3c4c291e2077a83809663f123731abe76'

def main():
    if os.environ.get('GITHUB_ACTIONS')!='true': raise SystemExit('Disposable runner only')
    lab=Path(os.environ['FOUNDATION_LAB']); bench=lab/'upgrade-bench';cli=lab/'tools/bin/bench'
    root=Path(__file__).resolve().parents[2]
    report={'status':'running','scope':'Isolated five-upstream-app bundle with a Frappe patch upgrade followed by a disposable restore of the pre-upgrade backup; other app revisions held fixed; not full production acceptance','from_commit':OLD,'to_commit':NEW,'checks':[]}
    def run(label,cmd,cwd=None,*,input_text=None,env_overrides=None):
        child_env=dict(os.environ)
        # The harness consumes these values itself and passes them to site_setup
        # over stdin; unrelated child tools do not inherit the credentials.
        for key in ('FOUNDATION_ROOT_PASSWORD','FOUNDATION_ADMIN_PASSWORD','FOUNDATION_UPGRADE_PASSWORD'):
            child_env.pop(key,None)
        child_env.update(env_overrides or {})
        options=dict(cwd=cwd or lab,env=child_env,text=True,capture_output=True,timeout=1200)
        if input_text is not None: options['input']=input_text
        r=subprocess.run([str(c) for c in cmd],**options)
        report['checks'].append({'name':label,'status':'pass' if r.returncode==0 else 'fail','exit_code':r.returncode})
        if r.returncode:
            # Site-setup credentials arrive through stdin. Upstream exceptions
            # may echo config values, so keep the report to a fixed label/status
            # and never serialize child stdout/stderr into artifacts.
            raise RuntimeError(
                f"{label} failed (exit {r.returncode}); child diagnostics were withheld")
        return r.stdout.strip()
    def b(label,*args):return run(label,[cli,*args],bench)
    def create_upgrade_site(label='new-upgrade-site', site='upgrade.localhost',
                            db='foundation_upgrade_probe', db_password=None):
        payload=json.dumps({
            'site':site,'db_name':db,
            'db_root_password':os.environ['FOUNDATION_ROOT_PASSWORD'],
            'admin_password':os.environ['FOUNDATION_ADMIN_PASSWORD'],
            'db_password':db_password or os.environ['FOUNDATION_UPGRADE_PASSWORD'],
            'db_host':'127.0.0.1','db_port':13306,'set_default_site':False,
        })
        return run(
            label,
            [os.environ['FOUNDATION_BENCH_PYTHON'],root/'tools/native/site_setup.py'],
            input_text=payload,
            env_overrides={
                'SITE_BENCH_DIR':str(bench),
                'SITE_PYTHON':str(bench/'env/bin/python'),
            })
    def product_backup():
        return run(
            'pre-upgrade-backup',
            [bench/'env/bin/python',root/'tools/native/run_product_backup.py','upgrade.localhost'],
            cwd=bench/'sites',
            env_overrides={'BENCH_DIR':str(bench),'SITE_NAME':'upgrade.localhost'})
    try:
        source=lab/'upgrade-frappe-source'
        run('clone-pinned-previous-release',['git','clone','--depth','1','--branch','v16.33.0','https://github.com/frappe/frappe',source])
        assert run('verify-old-source',['git','-C',source,'rev-parse','HEAD'])==OLD
        run('isolated-bench-init',[cli,'init',bench,'--frappe-path',source,'--python',os.environ['FOUNDATION_BENCH_PYTHON'],'--no-backups','--skip-redis-config-generation','--no-procfile','--skip-assets'])
        for k,v in {'redis_cache':'redis://127.0.0.1:12379','redis_queue':'redis://127.0.0.1:11379','redis_socketio':'redis://127.0.0.1:11379'}.items():b('config-'+k,'set-config','--global',k,v)
        create_upgrade_site()
        matrix=json.loads((root/'docs/engineering/foundation-version-matrix.json').read_text())
        pins={c['name']:c for c in matrix['components']}
        report['held_fixed_apps']={}
        for app in ('erpnext','education','payments','hrms'):
            b('get-'+app,'get-app','--skip-assets',str(lab/'sources'/app))
            sha=run('verify-'+app,['git','-C',bench/'apps'/app,'rev-parse','HEAD'])
            assert sha==pins[app]['commit']
            report['held_fixed_apps'][app]=sha
            b('install-'+app,'--site','upgrade.localhost','install-app',app)
        os.environ['FOUNDATION_BUSINESS_REPORT']=str(lab/'upgrade-business.json')
        os.environ['FOUNDATION_RESTORE_REPORT']=str(lab/'upgrade-preservation.json')
        run('old-bundle-native-business-fixture',[bench/'env/bin/python',root/'tools/foundation/runtime_smoke.py','upgrade.localhost'],bench/'sites')
        report['business_before']=json.loads(Path(os.environ['FOUNDATION_BUSINESS_REPORT']).read_text())
        b('old-migrate' ,'--site','upgrade.localhost','migrate')
        b('old-build','build')
        raw=b('create-native-upgrade-marker','--site','upgrade.localhost','execute','frappe.client.insert','--kwargs',json.dumps({'doc':{'doctype':'ToDo','description':'Validation immutable upgrade marker'}}))
        doc=json.loads(raw); name=doc['name']
        # Native site key + encrypted fixture BEFORE the backup: without a key
        # the pre-upgrade backup carries no key material, the restore adapter's
        # fail-closed key carry refuses, and ciphertext written after the backup
        # could never be proven to survive it. Same chain runtime_install runs
        # on foundation.localhost; the probe's hosted allow-list admits these
        # upgrade sites explicitly.
        os.environ['FOUNDATION_ENCRYPTION_KEY_REPORT']=str(lab/'upgrade-encryption-initialize.json')
        run('initialize-native-site-encryption-key',
            [bench/'env/bin/python',root/'tools/foundation/runtime_encryption_key.py',
             'initialize','upgrade.localhost'],cwd=bench/'sites')
        initialize_result=json.loads((lab/'upgrade-encryption-initialize.json').read_text())
        if initialize_result.get('status')!='pass':
            raise RuntimeError('native site encryption key was not initialized before the backup')
        report['site_encryption_key_initialized']=True
        os.environ['FOUNDATION_ENCRYPTION_KEY_REPORT']=str(lab/'upgrade-encryption-prepare.json')
        run('prepare-native-encrypted-fixture-before-backup',
            [bench/'env/bin/python',root/'tools/foundation/runtime_encryption_key.py',
             'prepare','upgrade.localhost'],cwd=bench/'sites')
        prepare_result=json.loads((lab/'upgrade-encryption-prepare.json').read_text())
        if prepare_result.get('status')!='pass':
            raise RuntimeError('native encrypted fixture was not written before the backup')
        report['encrypted_fixture_before_backup']=prepare_result['checks'][0]['observation']
        b('enable-upgrade-backup-encryption','--site','upgrade.localhost','execute',
          "frappe.db.set_single_value('System Settings', 'encrypt_backup', 1)")
        product_backup()
        run('fetch-pinned-target',['git','-C',bench/'apps/frappe','fetch','https://github.com/frappe/frappe',NEW])
        run('advance-isolated-dependency',['git','-C',bench/'apps/frappe','checkout','--detach',NEW])
        assert run('verify-new-source',['git','-C',bench/'apps/frappe','rev-parse','HEAD'])==NEW
        b('target-requirements','setup','requirements')
        b('target-migrate','--site','upgrade.localhost','migrate')
        b('target-build','build')
        after=json.loads(b('read-native-upgrade-marker','--site','upgrade.localhost','execute','frappe.client.get','--kwargs',json.dumps({'doctype':'ToDo','name':name})))
        assert after['description']==doc['description'] and after['creation']==doc['creation']
        run('upgraded-bundle-records-files-and-schema',[bench/'env/bin/python',root/'tools/foundation/runtime_restore.py','upgrade.localhost'],bench/'sites')
        report['business_after']=json.loads(Path(os.environ['FOUNDATION_RESTORE_REPORT']).read_text())
        report['native_record_preserved']=True
        b('target-replay-migrate','--site','upgrade.localhost','migrate')
        # Composition: restore the PRE-upgrade backup into a disposable
        # restore-named site in the same bench and prove the seeded business
        # data, files, schema and the pre-upgrade marker all came back. This is
        # the second half of the customer's required sequence (data exists →
        # backup → new version over old → data preserved → restore from backup
        # → data returned). target=disposable is admitted only for restore-named
        # sites that are not the production site, so production restore
        # semantics are unreachable from this harness.
        restore_site='upgrade-restore.localhost'
        backup_dir=bench/'sites'/'upgrade.localhost'/'private/backups'
        databases=list(backup_dir.glob('*-database-enc.sql.gz'))
        if not databases:
            raise RuntimeError('no encrypted database backup exists for the restore phase')
        database=max(databases,key=lambda path:path.stat().st_mtime_ns)
        backup_set=database.name[:-len('-database-enc.sql.gz')]
        sidecar=backup_dir/(backup_set+'-site_config_backup-enc.json')
        if not sidecar.is_file():
            raise RuntimeError('backup site-config sidecar is missing: '+sidecar.name)
        backup_encryption_key=json.loads(sidecar.read_text()).get('backup_encryption_key')
        if not isinstance(backup_encryption_key,str) or not backup_encryption_key:
            raise RuntimeError('site-config sidecar did not preserve backup_encryption_key')
        restore_artifacts={}
        for role,suffix in (('database','-database-enc.sql.gz'),
                            ('private_files','-private-files-enc.tar'),
                            ('public_files','-files-enc.tar')):
            artifact=backup_dir/(backup_set+suffix)
            if not artifact.is_file() or artifact.stat().st_size<=0:
                raise RuntimeError('pre-upgrade backup set is incomplete: '+artifact.name)
            restore_artifacts[role]={'bytes':artifact.stat().st_size,
                                     'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}
        report['restore_source_backup']=restore_artifacts
        create_upgrade_site('new-restore-upgrade-site',site=restore_site,
                            db='foundation_upgrade_restore_probe',
                            db_password=os.environ['FOUNDATION_UPGRADE_PASSWORD']+'-restore')
        target_backup_dir=bench/'sites'/restore_site/'private/backups'
        target_backup_dir.mkdir(parents=True,exist_ok=True)
        for suffix in ('-database-enc.sql.gz','-files-enc.tar','-private-files-enc.tar'):
            source_artifact=backup_dir/(backup_set+suffix)
            destination=target_backup_dir/source_artifact.name
            if destination.exists() or destination.is_symlink():
                raise RuntimeError('refusing to overwrite a pre-existing restore artifact')
            shutil.copy2(source_artifact,destination)
        run('restore-pre-upgrade-backup',
            [bench/'env/bin/python',root/'product/restore.py'],
            cwd=bench,
            input_text=json.dumps({
                'site':restore_site,
                'backup_set':backup_set,
                'encryption_key':backup_encryption_key,
                'db_root_password':os.environ['FOUNDATION_ROOT_PASSWORD'],
                'admin_password':os.environ['FOUNDATION_ADMIN_PASSWORD'],
                'target':'disposable',
            }),
            env_overrides={'BENCH_DIR':str(bench),'SITE_NAME':restore_site})
        original_config=json.loads((bench/'sites'/'upgrade.localhost'/'site_config.json').read_text())
        restore_config_file=bench/'sites'/restore_site/'site_config.json'
        restore_config=restore_key_into_config(original_config,json.loads(restore_config_file.read_text()))
        restore_config_file.write_text(json.dumps(restore_config,indent=2)+'\n')
        restore_config_file.chmod(0o600)
        if json.loads(restore_config_file.read_text()).get('encryption_key')!=original_config['encryption_key']:
            raise RuntimeError('restored site_config.json does not hold the source encryption key')
        b('restore-migrate','--site',restore_site,'migrate')
        os.environ['FOUNDATION_ENCRYPTION_KEY_REPORT']=str(lab/'upgrade-encryption-restore-verify.json')
        run('verify-encryption-key-survived-restore',
            [bench/'env/bin/python',root/'tools/foundation/runtime_encryption_key.py',
             'verify',restore_site],cwd=bench/'sites')
        key_verify=json.loads((lab/'upgrade-encryption-restore-verify.json').read_text())
        if key_verify.get('status')!='pass':
            raise RuntimeError('restored site could not decrypt content encrypted before the backup')
        report['encryption_key_restore_proof']=key_verify['checks'][0]['observation']
        os.environ['FOUNDATION_RESTORE_REPORT']=str(lab/'upgrade-restore-verification.json')
        run('restore-verification',
            [bench/'env/bin/python',root/'tools/foundation/runtime_restore.py',restore_site],
            cwd=bench/'sites')
        restored_marker=json.loads(b('read-restored-upgrade-marker','--site',restore_site,'execute','frappe.client.get',
                                     '--kwargs',json.dumps({'doctype':'ToDo','name':name})))
        if restored_marker.get('description')!=doc['description'] or restored_marker.get('creation')!=doc['creation']:
            raise RuntimeError('pre-upgrade marker did not survive the disposable restore: '
                               +json.dumps(restored_marker)[:250])
        report['restore_rollback']={
            'status':'pass','site':restore_site,'backup_set':backup_set,
            'target':'disposable','business_records_verified':True,
            'upgrade_marker_preserved':True,
            'verification_report':str(lab/'upgrade-restore-verification.json'),
        }
        report['status']='pass'
    except Exception as e:
        report['status']='fail';report['failure']=str(e)
    finally:
        Path(os.environ['FOUNDATION_UPGRADE_REPORT']).write_text(json.dumps(report,indent=2)+'\n')
    return 0 if report['status']=='pass' else 1
if __name__=='__main__':raise SystemExit(main())
