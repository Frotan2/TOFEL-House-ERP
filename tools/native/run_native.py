#!/usr/bin/env python3
"""Ephemeral hosted backend qualification. No production data or core edits."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import subprocess
import time
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
PYTHON_CONSTRAINTS = ROOT / 'tools' / 'foundation' / 'python-constraints.txt'
EXPORT_BRANCH = 'product-export'


def stage_owner_decision_ledger(lab_dir):
    """Stage the canonical ledger beside the resolved disposable app export."""
    source = ROOT / 'docs/owner-decisions.json'
    target = Path(lab_dir) / 'docs/owner-decisions.json'
    if target.exists() or target.is_symlink():
        if (target.is_symlink() or not target.is_file()
                or target.read_bytes() != source.read_bytes()):
            raise RuntimeError('Native test bench Owner ledger conflicts with the canonical copy')
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return target


def write_mysqldump_wrapper(wrapper_path, dump_binary, *, disable_column_statistics):
    """Write a POSIX wrapper without displacing MariaDB's first-option file flag.

    The native credential adapter supplies ``--defaults-extra-file`` as the
    first client option. MySQL clients require that option to remain first;
    prepending ``--column-statistics=0`` (as the previous wrapper did) makes
    mysqldump reject the safe credential-file option before it can connect.
    """
    column_statistics = ' --column-statistics=0' if disable_column_statistics else ''
    binary = shlex.quote(str(dump_binary))
    lines = [
        '#!/bin/sh',
        'set -eu',
        f'binary={binary}',
        'case "${1-}" in',
        '  --defaults-extra-file=*|--defaults-file=*)',
        '    defaults_option=$1',
        '    shift',
        f'    exec "$binary" "$defaults_option"{column_statistics} "$@"',
        '    ;;',
        '  --defaults-extra-file|--defaults-file)',
        '    if [ "$#" -lt 2 ]; then exit 2; fi',
        '    defaults_option=$1',
        '    defaults_value=$2',
        '    shift 2',
        f'    exec "$binary" "$defaults_option" "$defaults_value"{column_statistics} "$@"',
        '    ;;',
        '  *)',
        f'    exec "$binary"{column_statistics} "$@"',
        '    ;;',
        'esac',
        '',
    ]
    wrapper_path = Path(wrapper_path)
    wrapper_path.write_text('\n'.join(lines), encoding='utf-8')
    wrapper_path.chmod(0o700)
    return wrapper_path


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Hosted authorized branch only; no local/production execution')
    evidence = ROOT / '.foundation/placement-evidence';evidence.mkdir(parents=True, exist_ok=True)
    lab = Path(os.environ['RUNNER_TEMP']) / 'placement-runtime';lab.mkdir(mode=0o700)
    benchdir = lab / 'bench'; sources = lab / 'sources';sources.mkdir()
    matrix = json.loads((ROOT / 'docs/engineering/foundation-version-matrix.json').read_text())
    parts = {p['name']:p for p in matrix['components']}
    py = Path(os.environ['RUNNER_TEMP']) / 'foundation-runner-probe/python/bin/python3'
    secrets_ = [secrets.token_urlsafe(32) for _ in range(7)]
    rootpw, adminpw, dbpw, userpw, restorepw, failurepw, wrong_backup_key = secrets_
    for s in secrets_:print('::add-mask::'+s, flush=True)
    secretfile = lab/'db-password';secretfile.write_text(rootpw);secretfile.chmod(0o600)
    # The hosted image can supply a MySQL client while this qualification pins
    # MariaDB. MySQL 8's default histogram query is not implemented by MariaDB;
    # disable only that client-side optional metadata request, when supported.
    # Keep the wrapper ahead of Bench's PATH rather than changing the pinned DB.
    dump_binary = shutil.which('mysqldump')
    if not dump_binary:
        raise RuntimeError('Hosted runner has no mysqldump client for Bench backup')
    dump_help = subprocess.run([dump_binary, '--help'], text=True, capture_output=True, check=False).stdout
    dump_wrapper = lab/'tools/bin/mysqldump'; dump_wrapper.parent.mkdir(parents=True, exist_ok=True)
    write_mysqldump_wrapper(
        dump_wrapper,
        dump_binary,
        disable_column_statistics='--column-statistics' in dump_help,
    )
    env = dict(os.environ, PATH=str(lab/'tools/bin')+os.pathsep+os.environ['PATH'], UV_PYTHON_DOWNLOADS='never',
               UV_NATIVE_TLS='true', PYTHONUNBUFFERED='1', CI='1', PLACEMENT_TEST_PASSWORD=userpw,
               # Reviewed resolver constraints bind every bench init/get-app (uv or pip).
               UV_CONSTRAINT=str(PYTHON_CONSTRAINTS), PIP_CONSTRAINT=str(PYTHON_CONSTRAINTS),
               PLACEMENT_REPORT=str(evidence/'native-checks.json'))
    report = dict(scope='Synthetic content-governance backend increment; NOT full Placement qualification',
                  commit=os.environ['GITHUB_SHA'], run_id=os.environ['GITHUB_RUN_ID'], run_attempt=os.environ['GITHUB_RUN_ATTEMPT'],
                  status='running', checks=[], production='REJECT', runtime_complete=False)
    processes=[]
    site_roots=[benchdir/'sites']
    def redact(text):
        values=list(secrets_)
        for root in site_roots:
            for f in root.glob('*/site_config.json'):
                try:data=json.loads(f.read_text())
                except (OSError,json.JSONDecodeError):continue
                values.extend(str(v) for k,v in data.items()
                              if any(x in k.lower() for x in ['password','secret','encryption_key']) and v)
        for v in values:text=text.replace(v,'[REDACTED]')
        return text
    def run(label,args,cwd=None,timeout=1200,input_text=None,env_overrides=None):
        started=time.monotonic();print(label,flush=True)
        child_env = dict(env)
        child_env.update(env_overrides or {})
        options = dict(cwd=cwd or lab,env=child_env,text=True,capture_output=True,timeout=timeout)
        if input_text is not None:
            options["input"] = input_text
        p=subprocess.run([str(a) for a in args],**options)
        (evidence/(label+'.txt')).write_text(redact(p.stdout+p.stderr))
        report['checks'].append(dict(name=label,exit_code=p.returncode,seconds=round(time.monotonic()-started,3)))
        if p.returncode:
            # Surface the redacted tail of the failed step in the runner-result
            # annotation itself: retained-log artifacts are not always reachable
            # from every evidence-retrieval environment.
            tail=redact(p.stdout+p.stderr).strip()[-2500:]
            raise RuntimeError(f'{label} failed (exit {p.returncode}); see retained log\n--- {label} log tail ---\n{tail}')
        return p.stdout.strip()
    def run_refusal(label,args,cwd=None,timeout=1200,input_text=None,env_overrides=None):
        started=time.monotonic();print(label,flush=True)
        child_env=dict(env);child_env.update(env_overrides or {})
        options=dict(cwd=cwd or lab,env=child_env,text=True,capture_output=True,timeout=timeout)
        if input_text is not None:options['input']=input_text
        p=subprocess.run([str(a) for a in args],**options)
        safe_output=redact(p.stdout+p.stderr)
        (evidence/(label+'.txt')).write_text(safe_output)
        report['checks'].append(dict(name=label,exit_code=p.returncode,
                                     seconds=round(time.monotonic()-started,3),
                                     expected_failure=True))
        if p.returncode==0:
            raise RuntimeError(label+' unexpectedly succeeded; fail-closed restore proof failed')
        return p.returncode
    def bench(label,*args):return run(label,[lab/'tools/bin/bench',*args],benchdir)
    def create_site(label,site,site_db_password,set_default=False,bench_root=None):
        target_bench=Path(bench_root or benchdir)
        payload=json.dumps({'site':site,'db_root_password':rootpw,
                            'admin_password':adminpw,'db_password':site_db_password,
                            'db_host':'127.0.0.1','db_port':13306,
                            'set_default_site':set_default})
        return run(label,[py,ROOT/'tools/native/site_setup.py'],input_text=payload,
                   env_overrides={'SITE_BENCH_DIR':str(target_bench),
                                  'SITE_PYTHON':str(benchdir/'env/bin/python')})
    def isolated_bench(name):
        target=lab/name
        source_sites=(benchdir/'sites').resolve()
        sites=target/'sites'
        logs=target/'logs'
        target.mkdir(mode=0o700)
        sites.mkdir(mode=0o700)
        logs.mkdir(mode=0o700)
        resolved=sites.resolve()
        if (resolved==source_sites or source_sites in resolved.parents
                or resolved in source_sites.parents):
            raise RuntimeError('Isolated restore root overlaps the source Bench sites root')
        for registry in ('apps.txt','apps.json','common_site_config.json'):
            source=benchdir/'sites'/registry
            destination=sites/registry
            if source.is_symlink() or not source.is_file():
                raise RuntimeError('Source Bench registry is missing or unsafe: '+registry)
            if registry=='common_site_config.json':
                config=json.loads(source.read_text())
                config.pop('default_site',None)
                destination.write_text(json.dumps(config,indent=2)+'\n')
            else:
                shutil.copy2(source,destination)
            if destination.is_symlink() or not destination.is_file():
                raise RuntimeError('Isolated restore registry was not copied safely: '+registry)
        site_roots.append(sites)
        return target,sites
    def product_backup(label,site):
        return run(label,[benchdir/'env/bin/python',ROOT/'tools/native/run_product_backup.py',site],
                   cwd=benchdir/'sites',
                   env_overrides={'BENCH_DIR':str(benchdir),'SITE_NAME':site})
    try:
        run('python-version',[py,'--version']);run('node-version',['node','--version']);run('yarn-version',['yarn','--version'])
        run('tools-env',[py,'-m','venv',lab/'tools'])
        run('tools-install',[lab/'tools/bin/python','-m','pip','install','frappe-bench==5.31.0','uv==0.11.6'])
        (lab/'.yarnrc').write_text('--install.frozen-lockfile true\n--install.non-interactive true\n')
        for name in ('frappe','erpnext','education','payments','hrms'):
            d=sources/name;c=parts[name]
            run('init-'+name,['git','init',d]);run('origin-'+name,['git','-C',d,'remote','add','origin',c['repository']])
            run('fetch-'+name,['git','-C',d,'fetch','--depth','1','origin',c['commit']])
            run('checkout-'+name,['git','-C',d,'checkout','--detach','FETCH_HEAD'])
            assert run('sha-'+name,['git','-C',d,'rev-parse','HEAD'])==c['commit']
        for name,port in [('mariadb','13306:3306'),('redis-queue','11379:6379'),('redis-cache','12379:6379')]:
            image=parts['mariadb' if name=='mariadb' else 'redis']['image_digest'];assert '@sha256:' in image
            args=['docker','run','--detach','--name','placement-'+name,'--publish','127.0.0.1:'+port]
            if name=='mariadb':args+=['--mount',f'type=bind,source={secretfile},target=/run/secrets/db-password,readonly','--env','MARIADB_ROOT_PASSWORD_FILE=/run/secrets/db-password','--env','MARIADB_ROOT_HOST=%','--health-cmd','healthcheck.sh --connect --innodb_initialized','--health-interval','2s','--health-retries','30',image,'--character-set-server=utf8mb4','--collation-server=utf8mb4_unicode_ci']
            else:args+=[image]
            run('start-'+name,args)
        for _ in range(60):
            if subprocess.check_output(['docker','inspect','placement-mariadb','--format','{{.State.Health.Status}}'],text=True).strip()=='healthy':break
            time.sleep(2)
        else:raise RuntimeError('MariaDB readiness timeout')
        benchinit=[lab/'tools/bin/bench','init',benchdir,'--frappe-path',sources/'frappe','--python',py,'--no-backups','--skip-redis-config-generation','--no-procfile','--skip-assets','--verbose']
        run('bench-init',benchinit)
        for key,value in {'redis_cache':'redis://127.0.0.1:12379','redis_queue':'redis://127.0.0.1:11379','redis_socketio':'redis://127.0.0.1:11379'}.items():bench('config-'+key,'set-config','--global',key,value)
        for name in ('erpnext','education','payments','hrms'):bench('get-'+name,'get-app','--skip-assets',str(sources/name))
        run('patch-frappe-python-security-deps',[benchdir/'env/bin/python',
            ROOT/'tools/foundation/secure_frappe_python.py',benchdir/'apps/frappe'])
        run('install-frappe-python-security-deps',[lab/'tools/bin/uv','pip','install','--python',
            benchdir/'env/bin/python','--no-deps','--upgrade','GitPython==3.2.1',
            'Pillow==13.0.0','PyJWT==2.15.1','pypdf==6.21.4','oauthlib==4.0.0',
            'filelock==4.3.3'])
        run('refresh-frappe-security-metadata',[lab/'tools/bin/uv','pip','install','--python',
            benchdir/'env/bin/python','--no-deps','--reinstall','--editable',
            benchdir/'apps/frappe'])
        run('verify-frappe-python-security-deps',[benchdir/'env/bin/python',
            ROOT/'tools/foundation/secure_frappe_python.py',benchdir/'apps/frappe','--verify'])
        for name in ('foundation_security','toefl_house'):
            export=lab/'owned'/name;shutil.copytree(ROOT/'apps'/name,export,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
            run('export-init-'+name,['git','init','--initial-branch',EXPORT_BRANCH,export])
            run('export-add-'+name,['git','-C',export,'add','.'])
            run('export-commit-'+name,['git','-C',export,'-c','user.name=Synthetic qualification','-c','user.email=validation@example.test','commit','-m','Exact app export '+os.environ['GITHUB_SHA']])
            bench('get-'+name,'get-app','--soft-link','--skip-assets',str(export))
        stage_owner_decision_ledger(lab)
        run('guard-all-weasyprint-entrypoints',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_weasyprint.py',benchdir/'apps/frappe'])
        run('fix-setup-sidebar-lifecycle',[benchdir/'env/bin/python',ROOT/'tools/foundation/fix_setup_sidebar.py',benchdir/'apps/frappe'])
        run('patch-frappe-untrusted-json-boundary',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_frappe_orjson.py',benchdir/'apps/frappe'])
        run('patch-hrms-editor-dependencies',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_hrms.py',benchdir/'apps/hrms'])
        run('lock-banking-dependencies',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_hrms.py',benchdir/'apps/erpnext','--banking'])
        run('install-education-frontend-frozen',['yarn','install','--frozen-lockfile','--non-interactive'],cwd=benchdir/'apps/education/frontend')
        run('secure-deepmerge-installed-sources',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_deepmerge.py',benchdir/'apps','--apps'])
        run('secure-uri-decoder-installed-sources',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_uri_decoder.py',benchdir/'apps'])
        run('pip-check',[lab/'tools/bin/uv','pip','check','--python',benchdir/'env/bin/python'])
        for site in ('placement-test.localhost','placement-second.localhost'):
            create_site('new-'+site,site,dbpw)
            for name in ('erpnext','education','payments','hrms','foundation_security','toefl_house'):bench('install-'+site+'-'+name,'--site',site,'install-app',name)
            for key in ('allow_tests','toefl_house_synthetic_only','disable_website_cache'):bench('enable-'+site+'-'+key,'--site',site,'set-config',key,'1','--parse')
            bench('migrate-'+site,'--site',site,'migrate');bench('migrate-replay-'+site,'--site',site,'migrate')
        run('setup-native-static-assets',
            [benchdir/'env/bin/python', ROOT/'tools/native/native_wsgi.py', '--setup-assets', 'placement-test.localhost'],
            benchdir/'sites')
        log=lab/'gunicorn.log';stream=log.open('w')
        server=subprocess.Popen([str(benchdir/'env/bin/gunicorn'),'--bind','127.0.0.1:18000','--workers','2',
                                 '--pythonpath',str(ROOT/'tools/native'),'native_wsgi:application'],
                                cwd=benchdir/'sites',env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
        processes.append((server,stream,log))
        run('security-site-acceptance',
            [benchdir/'env/bin/python',ROOT/'tools/native/security_acceptance.py'],benchdir/'sites')
        run('native-acceptance',[benchdir/'env/bin/python',ROOT/'tools/native/native_checks.py'],benchdir/'sites')
        # Research native credit/payout semantics in its own NEW database with
        # no owned app installed. Never relax the owned Student Pay/JE guards.
        create_site('new-refund-accounting-research-site','refund-probe.localhost',dbpw)
        for app in ('erpnext','education'):
            bench('install-refund-probe-'+app,'--site','refund-probe.localhost','install-app',app)
        for setting in ('allow_tests','toefl_house_synthetic_only'):
            bench('guard-refund-probe-'+setting,'--site','refund-probe.localhost','set-config',setting,'1','--parse')
        run('native-refund-accounting-research',
            [benchdir/'env/bin/python',ROOT/'tools/native/tuition_refund_accounting_probe.py'],benchdir/'sites',
            env_overrides={'TUITION_PROBE_REPORT':str(evidence/'tuition-refund-native-accounting.json')})
        # Assert the complete set of executed business receipts before treating
        # the native suite as product-facing hosted acceptance. CI still cannot
        # approve Owner Windows, backup/restore or real student operations.
        run('final-hosted-business-acceptance',
            [py,ROOT/'tools/native/final_acceptance_report.py',
             evidence/'native-checks.json',evidence/'final-hosted-acceptance.json'])
        # GHSA-VHRC residual 1 tooling on the real site: save-path containment, read-only audit
        # classification and output discipline, using synthetic Note rows rolled back at the end.
        run('stored-html-real-site',[benchdir/'env/bin/python',ROOT/'tools/native/stored_html_check.py'],benchdir/'sites')
        # D8-scoped synthetic persistence rehearsal. The product adapter calls
        # pinned Frappe native backup/restore while moving GPG/MariaDB secrets
        # off child argv. This is not Owner evidence, offsite backup, production
        # recovery objective, or a topology claim.
        expectation=lab/'product-restore-expectation.json'
        env['PLACEMENT_RESTORE_EXPECTATION']=str(expectation)
        env['PLACEMENT_RESTORE_REPORT']=str(expectation)
        run('capture-product-restore-snapshot',[benchdir/'env/bin/python',ROOT/'tools/native/runtime_restore.py','capture','placement-test.localhost'],benchdir/'sites')
        bench('enable-native-backup-encryption','--site','placement-test.localhost','execute',
              "frappe.db.set_single_value('System Settings', 'encrypt_backup', 1)")
        product_backup('backup-placement-test-with-files','placement-test.localhost')
        backup_dir=benchdir/'sites'/'placement-test.localhost'/'private/backups'
        database_suffix='-database-enc.sql.gz'
        database=max(backup_dir.glob('*'+database_suffix),key=lambda p:p.stat().st_mtime_ns)
        backup_set=database.name[:-len(database_suffix)]
        private_files=backup_dir/(backup_set+'-private-files-enc.tar')
        public_files=backup_dir/(backup_set+'-files-enc.tar')
        for artifact in (database,private_files,public_files):
            if not artifact.is_file() or artifact.stat().st_size <= 0:
                raise RuntimeError('Native encrypted backup set is incomplete: '+artifact.name)
        sidecar=backup_dir/(backup_set+'-site_config_backup-enc.json')
        recovered_backup_config=json.loads(sidecar.read_text())
        backup_encryption_key=recovered_backup_config.get('backup_encryption_key')
        if not isinstance(backup_encryption_key,str) or not backup_encryption_key:
            raise RuntimeError('Native site-config sidecar did not preserve backup_encryption_key')
        report['product_backup']={label:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for label,p in
                                  (('database',database),('private_files',private_files),('public_files',public_files))}
        source_artifacts=(database,public_files,private_files)
        source_bytes=sum(artifact.stat().st_size for artifact in source_artifacts)
        required_free_bytes=max(1024**3,source_bytes*5)
        source_config_file=benchdir/'sites'/'placement-test.localhost'/'site_config.json'
        source_config_hash=hashlib.sha256(source_config_file.read_bytes()).hexdigest()
        source_config=json.loads(source_config_file.read_text())

        # Negative rehearsal: use a second, distinct target root and database,
        # provide a deliberately wrong backup key, and require the native adapter
        # to fail without mutating the preserved source or leaking a staging dir.
        failure_site='placement-restore-failure.localhost'
        failure_bench,failure_sites=isolated_bench('isolated-restore-failure-bench')
        failure_free=shutil.disk_usage(failure_sites).free
        if failure_free < required_free_bytes:
            raise RuntimeError('Insufficient free space for isolated restore failure rehearsal')
        create_site('new-placement-restore-failure-site',failure_site,failurepw,
                    bench_root=failure_bench)
        failure_backup_dir=failure_sites/failure_site/'private/backups'
        failure_backup_dir.mkdir(parents=True,exist_ok=True)
        for artifact in source_artifacts:
            copied=failure_backup_dir/artifact.name
            shutil.copy2(artifact,copied)
            if (copied.stat().st_size!=artifact.stat().st_size
                    or hashlib.sha256(copied.read_bytes()).hexdigest()!=
                       hashlib.sha256(artifact.read_bytes()).hexdigest()):
                raise RuntimeError('Failure-rehearsal artifact copy did not verify')
        temp_before={p.name for p in Path('/tmp').glob('toefl-house-native-restore-*')}
        failure_payload=json.dumps({
            'site':failure_site,'backup_set':backup_set,'encryption_key':wrong_backup_key,
            'db_root_password':rootpw,'admin_password':adminpw,
            'target':'disposable'})
        failure_rc=run_refusal('restore-wrong-key-must-fail',
            [benchdir/'env/bin/python',ROOT/'product/restore.py'],cwd=failure_bench,
            input_text=failure_payload,
            env_overrides={'BENCH_DIR':str(failure_bench),'SITE_NAME':failure_site})
        temp_after={p.name for p in Path('/tmp').glob('toefl-house-native-restore-*')}
        if temp_after!=temp_before:
            raise RuntimeError('Failed restore left disposable native staging material behind')
        if hashlib.sha256(source_config_file.read_bytes()).hexdigest()!=source_config_hash:
            raise RuntimeError('Failed isolated restore changed the source site configuration')
        for label,artifact in (('database',database),('private_files',private_files),
                               ('public_files',public_files)):
            if hashlib.sha256(artifact.read_bytes()).hexdigest()!=report['product_backup'][label]['sha256']:
                raise RuntimeError('Failed isolated restore modified preserved source backup material')
        shutil.rmtree(failure_bench)
        if failure_bench.exists():
            raise RuntimeError('Failure-rehearsal cleanup escaped its disposable target contract')
        report['restore_failure_rehearsal']={
            'status':'pass','wrong_key_refused':True,'restore_exit_code':failure_rc,
            'temporary_stage_cleaned':True,'source_backup_hashes_unchanged':True,
            'source_site_config_unchanged':True,'cleanup_confined_to_failure_target':True,
            'isolated_site_data_root':True,
        }

        restore_site='placement-restore.localhost'
        restore_bench,restore_sites=isolated_bench('isolated-restore-bench')
        free_bytes=shutil.disk_usage(restore_sites).free
        if free_bytes < required_free_bytes:
            raise RuntimeError('Insufficient free space for isolated restore rehearsal; target site was not created')
        create_site('new-placement-restore-site',restore_site,restorepw,bench_root=restore_bench)
        restore_backup_dir=restore_sites/restore_site/'private/backups'
        restore_backup_dir.mkdir(parents=True,exist_ok=True)
        for artifact in source_artifacts:
            copied=restore_backup_dir/artifact.name
            shutil.copy2(artifact,copied)
            source_hash=hashlib.sha256(artifact.read_bytes()).hexdigest()
            copied_hash=hashlib.sha256(copied.read_bytes()).hexdigest()
            if copied.stat().st_size != artifact.stat().st_size or copied_hash != source_hash:
                raise RuntimeError('Isolated restore artifact copy failed size/hash verification')
        report['restore_preflight']={
            'target_site':restore_site,
            'source_artifact_bytes':source_bytes,
            'free_bytes_before_copy':free_bytes,
            'required_free_bytes':required_free_bytes,
            'copy_hashes_verified':True,
            'isolated_site_data_root':True,
            'source_sites_root_mounted':False,
        }
        restore_payload=json.dumps({'site':restore_site,'backup_set':backup_set,
                                    'encryption_key':backup_encryption_key,
                                    'db_root_password':rootpw,'admin_password':adminpw,
                                    'target':'disposable'})
        run('restore-placement-test-with-files',
            [benchdir/'env/bin/python',ROOT/'product/restore.py'],cwd=restore_bench,
            input_text=restore_payload,
            env_overrides={'BENCH_DIR':str(restore_bench),'SITE_NAME':restore_site})
        restore_config_file=restore_sites/restore_site/'site_config.json'
        restore_config=json.loads(restore_config_file.read_text())
        assert source_config['db_name'] != restore_config['db_name']
        assert source_config.get('db_password') != restore_config.get('db_password')
        assert source_config.get('encryption_key')
        restore_config['encryption_key'] = source_config['encryption_key']
        for key in ('allow_tests','toefl_house_synthetic_only','disable_website_cache'):restore_config[key]=source_config[key]
        restore_config_file.write_text(json.dumps(restore_config,indent=2)+'\n');restore_config_file.chmod(0o600)
        report['product_restore_context']={
            'separate_database':True,'source_db_credentials_copied':False,
            'site_encryption_key_restored':True,'site':restore_site,
            'isolated_site_data_root':True,'restore_root_outside_source_bench':True,
        }
        run('migrate-placement-restore-site',
            [benchdir/'env/bin/python',ROOT/'tools/native/migrate_restore_site.py',restore_site],
            cwd=restore_sites,
            env_overrides={'PLACEMENT_RESTORE_SITES_ROOT':str(restore_sites)})
        if hashlib.sha256(source_config_file.read_bytes()).hexdigest()!=source_config_hash:
            raise RuntimeError('Isolated restore changed the source site configuration')
        product_restore=evidence/'product-restore-result.json';env['PLACEMENT_RESTORE_REPORT']=str(product_restore)
        run('verify-product-restore-snapshot',
            [benchdir/'env/bin/python',ROOT/'tools/native/runtime_restore.py','verify',restore_site],
            restore_sites)
        report['product_restore']=json.loads(product_restore.read_text())

        # Native Frappe restore must not alter the preserved source backup set.
        for label, artifact in (('database', database), ('private_files', private_files),
                                ('public_files', public_files)):
            actual_hash = hashlib.sha256(artifact.read_bytes()).hexdigest()
            expected_hash = report['product_backup'][label]['sha256']
            if actual_hash != expected_hash:
                raise RuntimeError(f'Native restore modified the preserved source {label} backup')

        # Capture all eight owner-policy records and live resolver outputs on
        # the disposable restore target. Owner Operations gets a synthetic,
        # validated public-key policy here (after the backup exercise) so it
        # cannot affect the backup key/custody path used above.
        policy_expectation = lab/'policy-restart-expectation.json'
        env['PLACEMENT_POLICY_RESTART_EXPECTATION'] = str(policy_expectation)
        run('capture-policy-resolvers-before-service-restart',
            [benchdir/'env/bin/python', ROOT/'tools/native/policy_restart_check.py',
             'capture', restore_site], restore_sites)

        # A direct Python verifier is not enough: restart the actual web service,
        # route a request to the distinct restore site, and repeat the integrity
        # checks after the service restart.
        old_server, old_stream, old_log = processes.pop()
        try:
            os.killpg(old_server.pid, signal.SIGTERM)
            old_server.wait(timeout=20)
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            os.killpg(old_server.pid, signal.SIGKILL)
            old_server.wait(timeout=10)
        old_stream.close()
        (evidence/'gunicorn-before-restore-restart.txt').write_text(redact(old_log.read_text()))
        run('setup-restored-native-static-assets',
            [benchdir/'env/bin/python', ROOT/'tools/native/native_wsgi.py', '--setup-assets', restore_site],
            restore_sites)
        restart_log = lab/'gunicorn-after-restore-restart.log'
        restart_stream = restart_log.open('w')
        server = subprocess.Popen(
            [str(benchdir/'env/bin/gunicorn'), '--bind', '127.0.0.1:18000',
             '--workers', '2', '--pythonpath', str(ROOT/'tools/native'), 'native_wsgi:application'],
            cwd=restore_sites, env=env, stdout=restart_stream,
            stderr=subprocess.STDOUT, start_new_session=True)
        processes.append((server, restart_stream, restart_log))
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        login_form = urllib.parse.urlencode(
            {"usr": "Administrator", "pwd": adminpw}).encode("utf-8")
        response_status = None
        last_http_error = None
        for _ in range(60):
            try:
                # A real login (JSON API, no asset rendering) confirms the
                # restored site is serving and its session/auth path works.
                # Page rendering pulls skipped assets (500 via bundled_asset)
                # and get_logged_user requires an established session, so log
                # in as Administrator on the Host-resolved restore site.
                request = urllib.request.Request(
                    "http://127.0.0.1:18000/api/method/login",
                    data=login_form, headers={"Host": restore_site})
                with opener.open(request, timeout=5) as response:
                    body = json.loads(
                        response.read().decode("utf-8", "replace"))
                    response_status = response.status
                    if (response.status == 200
                            and body.get("message") == "Logged In"):
                        break
                    last_http_error = "HTTP %s %s" % (
                        response.status, body.get("message"))
            except urllib.error.HTTPError as exc:
                body = exc.read(1000).decode('utf-8', errors='replace').replace('\\n', ' ')[:300]
                last_http_error = f'HTTP {exc.code}: {body}'
                if exc.code < 500:
                    break
            except (OSError, urllib.error.URLError) as exc:
                last_http_error = type(exc).__name__
            time.sleep(2)
        if response_status != 200:
            try:
                restart_stream.flush()
                restart_tail = redact(restart_log.read_text(errors='replace')[-2500:])
            except OSError:
                restart_tail = '[restart log unavailable]'
            raise RuntimeError(
                'Restored site did not answer its health request after web-service restart: '
                + str(last_http_error) + '\\n--- restarted Gunicorn log tail ---\\n' + restart_tail)
        restarted_restore = evidence/'product-restore-after-restart.json'
        env['PLACEMENT_RESTORE_REPORT'] = str(restarted_restore)
        run('verify-product-restore-after-service-restart',
            [benchdir/'env/bin/python', ROOT/'tools/native/runtime_restore.py',
             'verify', restore_site], restore_sites)
        report['product_restore_after_restart'] = json.loads(restarted_restore.read_text())
        run('verify-policy-resolvers-after-service-restart',
            [benchdir/'env/bin/python', ROOT/'tools/native/policy_restart_check.py',
             'verify', restore_site], restore_sites)
        report['policy_restart_check'] = {
            'status': 'pass',
            'policy_resolvers': [
                'catalog_linkage', 'returning_student', 'enrollment_exit', 'billing',
                'roster_change', 'attendance_correction', 'adjustment_posting',
                'owner_operations',
            ],
            'owner_operations_backup_consumer_verified': True,
        }
        report['product_restore_restart'] = {
            'web_service_restarted': True,
            'restore_site_http_status': response_status,
            'source_backup_hashes_unchanged': True,
            'target_site': restore_site,
        }
        report['runtime_complete']=True
        report['installed_apps']=bench('list-apps','--site','placement-test.localhost','list-apps','--format','json')
        for name in ('frappe','erpnext','education','payments','hrms'):
            d=benchdir/'apps'/name
            assert run('final-sha-'+name,['git','-C',d,'rev-parse','HEAD'])==parts[name]['commit']
            changed=run('unchanged-'+name,['git','-C',d,'diff','--name-only']).splitlines()
            if name=='frappe':
                # Only the hash-bound renderer guard, the untrusted-json
                # boundary and the reviewed dependency uplifts may differ
                # from the upstream checkout; all other tracked files must
                # stay pinned.
                assert changed==['frappe/app.py', 'frappe/public/js/frappe/ui/sidebar/sidebar.js', 'frappe/utils/__init__.py', 'frappe/utils/data.py', 'frappe/utils/safe_exec.py', 'frappe/utils/weasyprint.py', 'pyproject.toml'], changed
                run('verify-final-setup-sidebar',[benchdir/'env/bin/python',
                    ROOT/'tools/foundation/fix_setup_sidebar.py',d,'--verify'])
                run('verify-final-untrusted-json-boundary',[benchdir/'env/bin/python',
                    ROOT/'tools/foundation/secure_frappe_orjson.py',d,'--verify'])
                run('verify-final-weasyprint-guard',[benchdir/'env/bin/python',
                    ROOT/'tools/foundation/secure_weasyprint.py',d,'--verify'])
                run('verify-final-frappe-python-security',[benchdir/'env/bin/python',
                    ROOT/'tools/foundation/secure_frappe_python.py',d,'--verify'])
            elif name in ('hrms', 'erpnext'):
                # Explicitly reviewed lock overlays, verified byte-for-byte;
                # no other upstream file may change.
                expected = (['frontend/package.json', 'frontend/yarn.lock', 'roster/package.json', 'roster/yarn.lock']
                            if name == 'hrms' else ['banking/package.json', 'banking/yarn.lock'])
                assert changed == expected, (name, changed)
                run('verify-security-locks-'+name, [benchdir/'env/bin/python',
                    ROOT/'tools/foundation/secure_hrms.py',d,'--verify'] + (['--banking'] if name == 'erpnext' else []))
            else:
                assert not changed, (name,changed)
        run('verify-final-hrms-editor',[benchdir/'env/bin/python',
            ROOT/'tools/foundation/secure_hrms.py',benchdir/'apps/hrms','--verify'])
        run('verify-final-deepmerge-sources',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_deepmerge.py',benchdir/'apps','--apps','--verify','--report',evidence/'deepmerge-distribution.json'])
        run('verify-final-uri-decoder-sources',[benchdir/'env/bin/python',ROOT/'tools/foundation/secure_uri_decoder.py',benchdir/'apps','--verify','--report',evidence/'uri-decoder-distribution.json'])
        report['status']='pass'
    except Exception as exc:
        report['status']='fail';report['failure']=redact(str(exc));print(report['failure'],flush=True)
        # Surface the failure as a check-run annotation.
        #
        # The job log is stored on a results blob that is not always
        # retrievable (the host returns EOF), which left a failing scenario
        # completely undiagnosable through the API: the run reported "failure"
        # at a step name and nothing else. Annotations are retrievable, so the
        # redacted traceback tail is emitted here as well. This adds
        # diagnosability only - the exit code and report status are unchanged.
        import traceback
        detail=redact(traceback.format_exc())
        report['traceback']=detail
        # Emit the exception type and the failing frames, not the tail of the
        # formatted text: an exception whose message embeds library warnings
        # pushes the actual `File .../line N` frames out of a fixed-size tail,
        # which is what happened on run 35420617771.
        frames=traceback.extract_tb(exc.__traceback__)
        emit=[f'{type(exc).__name__}: {redact(str(exc))[:600]}']
        emit += [f'at {f.filename}:{f.lineno} in {f.name}' for f in frames[-8:]]
        emit += [f'src> {redact((f.line or "").strip())[:300]}' for f in frames[-4:]]
        for line in emit:
            safe=line.replace('%','%25').replace('\r','%0D').replace('\n','%0A')
            print('::error::'+safe,flush=True)
    finally:
        for proc,stream,log in processes:
            try:
                os.killpg(proc.pid,signal.SIGTERM);proc.wait(timeout=20)
            except ProcessLookupError:pass
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait(timeout=10)
            stream.close();(evidence/'gunicorn.txt').write_text(redact(log.read_text()))
        for name in ('mariadb','redis-queue','redis-cache'):
            subprocess.run(['docker','rm','--force','--volumes','placement-'+name],capture_output=True,timeout=30)
        secretfile.unlink(missing_ok=True)
        for p in evidence.glob('*.json'):p.write_text(redact(p.read_text()))
        (evidence/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    return 0 if report['status']=='pass' else 1


if __name__=='__main__':raise SystemExit(main())
