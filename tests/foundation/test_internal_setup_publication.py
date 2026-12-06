"""Offline state-machine tests for the actual internal Setup publication step.

These mock GitHub APIs; they do not establish live GitHub or artifact qualification.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / '.github/workflows/product-image.yml'
FAKE_GH = r'''#!/usr/bin/env python3
import hashlib, json, os, pathlib, sys
p = pathlib.Path(os.environ['FAKE_STATE'])
s = json.loads(p.read_text())
a = sys.argv[1:]
def save(): p.write_text(json.dumps(s))
def output(x): print(json.dumps(x))
if a[:2] == ['run', 'download']:
    d = pathlib.Path(a[a.index('--dir') + 1]); exe = d / 'TOEFL-House-ERP-Setup-TEST.exe'
    exe.write_bytes(b'authenticated installer')
    (d / (exe.name + '.sha256')).write_text(hashlib.sha256(exe.read_bytes()).hexdigest() + '  ' + exe.name + '\n')
    online = d / 'TOEFL-House-ERP-Online-Setup.exe'
    online.write_bytes(b'authenticated online installer')
    (d / (online.name + '.sha256')).write_text(hashlib.sha256(online.read_bytes()).hexdigest() + '  ' + online.name + '\n')
elif a[:2] == ['attestation', 'verify']:
    pass
elif a[:2] == ['release', 'create']:
    s['release'] = {'id': 99, 'tag_name': a[2], 'target_commitish': os.environ['GITHUB_SHA'], 'prerelease': True, 'draft': True, 'assets': []}
    s['hidden'] = 2; save()
    if s.get('lost_create'): sys.exit(1)
elif a[:2] == ['release', 'upload']:
    f = pathlib.Path(a[3]); data = f.read_bytes()
    s['release']['assets'].append({'name': f.name, 'digest': 'sha256:' + hashlib.sha256(data).hexdigest(), 'state': 'uploaded', 'size': len(data)})
    s['uploads'] = s.get('uploads', 0) + 1; save()
    if s.get('lost_upload') and s['uploads'] == 1: sys.exit(1)
elif a[0] == 'api':
    if '--paginate' in a:
        if s.get('fail_list'): sys.exit(1)
        if s.get('hidden', 0): s['hidden'] -= 1; save(); output([])
        else: output([s['release']] if s.get('release') else [])
    elif any('/git/ref/heads/main' in v for v in a): print(os.environ['GITHUB_SHA'])
    elif '--method' in a and a[a.index('--method') + 1] == 'POST' and any(v.endswith('/git/refs') for v in a):
        if s.get('fail_tag_create'): sys.exit(1)
        s['tag_sha'] = os.environ['GITHUB_SHA']; s['tag_type'] = 'commit'
        s['tag_creates'] = s.get('tag_creates', 0) + 1; save()
        if s.get('lost_tag_create'): sys.exit(1)
        output({'object': {'type': s['tag_type'], 'sha': s['tag_sha']}})
    elif any('/git/ref/tags/' in v for v in a):
        if s.get('tag_lookup_error') or not s.get('tag_sha'):
            status = s.get('tag_lookup_error', 404)
            if '--include' in a: print('HTTP/2 ' + str(status) + '\n')
            print('gh: tag lookup failed', file=sys.stderr); sys.exit(1)
        output({'object': {'type': s.get('tag_type', 'commit'), 'sha': s['tag_sha']}})
    elif '--method' in a and a[a.index('--method') + 1] == 'PATCH':
        s['release']['draft'] = False; s['patches'] = s.get('patches', 0) + 1; save(); output(s['release'])
    elif any('/releases/99' in v for v in a): output(s['release'])
    else: raise RuntimeError(a)
else: raise RuntimeError(a)
'''


class PublicationStateMachine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.bin / 'gh').write_text(FAKE_GH)
        (self.bin / 'gh').chmod(0o755)
        (self.bin / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (self.bin / 'sleep').chmod(0o755)
        self.state = self.root / 'state.json'
        self.state.write_text(json.dumps({'lost_create': True, 'lost_upload': True}))
        text = WORKFLOW.read_text().split('      - name: Authenticate the exact-main installer and publish a direct EXE\n', 1)[1]
        script = text.split('        run: |\n', 1)[1]
        self.script = self.root / 'publish.sh'
        # The publication job is the final block in this workflow.
        self.script.write_text('\n'.join(line[10:] if line.startswith('          ') else line for line in script.splitlines()) + '\n')
        subprocess.run(['bash', '-n', str(self.script)], check=True)
        self.calls = 0

    def run_job(self):
        self.calls += 1
        runner = self.root / f'runner-{self.calls}'
        runner.mkdir()
        env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                   FAKE_STATE=str(self.state), RUNNER_TEMP=str(runner),
                   GITHUB_REPOSITORY='example/repo', GITHUB_SHA='a' * 40, GITHUB_RUN_ID='123')
        return subprocess.run(['bash', str(self.script)], env=env, capture_output=True, text=True)

    def test_lost_responses_resume_and_rerun_is_idempotent(self):
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text())
        self.assertEqual(state['uploads'], 4)
        self.assertEqual(state['patches'], 1)
        self.assertEqual(state['tag_creates'], 1)
        self.assertEqual(state['tag_sha'], 'a' * 40)
        self.assertEqual(state['tag_type'], 'commit')
        self.assertFalse(state['release']['draft'])
        self.assertEqual({asset['name'] for asset in state['release']['assets']}, {
            'TOEFL-House-ERP-Setup.exe', 'TOEFL-House-ERP-Setup.exe.sha256',
            'TOEFL-House-ERP-Online-Setup.exe', 'TOEFL-House-ERP-Online-Setup.exe.sha256',
        })
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text())
        self.assertEqual(state['uploads'], 4)
        self.assertEqual(state['patches'], 1)
        self.assertEqual(state['tag_creates'], 1)

    def test_wrong_existing_asset_never_overwritten(self):
        self.assertEqual(self.run_job().returncode, 0)
        state = json.loads(self.state.read_text())
        state['release']['assets'][0]['digest'] = 'sha256:' + '0' * 64
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('refusing overwrite', result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['uploads'], 4)

    def test_failed_discovery_does_not_create_release(self):
        state = json.loads(self.state.read_text())
        state['fail_list'] = True
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('refusing to create', result.stderr)
        self.assertNotIn('release', json.loads(self.state.read_text()))

    def test_wrong_release_target_never_modified(self):
        self.assertEqual(self.run_job().returncode, 0)
        state = json.loads(self.state.read_text())
        state['release']['target_commitish'] = 'b' * 40
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('metadata does not match', result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['uploads'], 4)

    def test_wrong_tag_never_published(self):
        state = json.loads(self.state.read_text())
        state['tag_sha'] = 'b' * 40
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not point to exact source', result.stderr)
        state = json.loads(self.state.read_text())
        self.assertTrue(state['release']['draft'])
        self.assertEqual(state.get('patches', 0), 0)

    def test_tag_lookup_error_never_creates_or_publishes(self):
        state = json.loads(self.state.read_text())
        state['tag_lookup_error'] = 403
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Tag lookup failed', result.stderr)
        state = json.loads(self.state.read_text())
        self.assertNotIn('tag_creates', state)
        self.assertEqual(state.get('patches', 0), 0)
        self.assertTrue(state['release']['draft'])

    def test_existing_draft_with_uploaded_assets_and_no_tag_recovers(self):
        state = json.loads(self.state.read_text())
        state['tag_lookup_error'] = 403
        self.state.write_text(json.dumps(state))
        self.assertNotEqual(self.run_job().returncode, 0)
        state = json.loads(self.state.read_text())
        self.assertEqual(state['uploads'], 4)
        self.assertTrue(state['release']['draft'])
        del state['tag_lookup_error']
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text())
        self.assertEqual(state['uploads'], 4)
        self.assertEqual(state['tag_creates'], 1)
        self.assertEqual(state['patches'], 1)
        self.assertFalse(state['release']['draft'])

    def test_failed_tag_create_never_publishes(self):
        state = json.loads(self.state.read_text())
        state['fail_tag_create'] = True
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        state = json.loads(self.state.read_text())
        self.assertNotIn('tag_sha', state)
        self.assertEqual(state.get('patches', 0), 0)
        self.assertTrue(state['release']['draft'])

    def test_lost_tag_create_response_is_verified_before_publication(self):
        state = json.loads(self.state.read_text())
        state['lost_tag_create'] = True
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text())
        self.assertEqual(state['tag_creates'], 1)
        self.assertFalse(state['release']['draft'])

    def test_annotated_tag_is_not_accepted(self):
        state = json.loads(self.state.read_text())
        state.update(tag_sha='a' * 40, tag_type='tag')
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('lightweight tag', result.stderr)
        state = json.loads(self.state.read_text())
        self.assertNotIn('tag_creates', state)
        self.assertEqual(state.get('patches', 0), 0)
        self.assertTrue(state['release']['draft'])

    def test_missing_tag_on_published_release_is_not_recreated(self):
        self.assertEqual(self.run_job().returncode, 0)
        state = json.loads(self.state.read_text())
        del state['tag_sha']
        self.state.write_text(json.dumps(state))
        result = self.run_job()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Published release has no tag', result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['tag_creates'], 1)


if __name__ == '__main__':
    unittest.main()
