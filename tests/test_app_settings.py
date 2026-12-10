#!/usr/bin/env python3
"""The app settings contract (protocol v2) of this package, checked without podman, systemd or a real install.

The Cockpit page (Tools > Applications > <app> > Settings) runs scripts/settings.py, a stub that only runs the shared
engine vendored at scripts/lib/woow_app_settings.py, against config/settings.json. This test:

  pins     the engine to the pinned 2.0.4 candidate SHA-256 and the stub to the canonical one (Woow_cockpit app-settings/)
  checks   config/settings.json with the engine's own validation
  runs     the real commands in a throwaway HOME with fake systemctl, systemd-run and podman on PATH:
             get     a fresh HOME holding only the example env file(s): ok, schema 2, every field, no problem
             apply   values are stored (env files stay 0600) and handed to `systemd-run --user ... -I <engine> run`;
                     a secret reaches podman on stdin only and is never in argv, logs or state files
             run     in a copy of the package whose installer/action scripts are recorders, the background run
                     executes the declared installer and try-restarts the declared units that are running

Run: python3 tests/test_app_settings.py  (stdlib only; also collected by python3 -m unittest / pytest)
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

# Importing the engine (load_engine) must not leave scripts/lib/__pycache__ in the checkout.
sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent
ENGINE = REPO / 'scripts/lib/woow_app_settings.py'
STUB = REPO / 'scripts/settings.py'
MANIFEST = REPO / 'config/settings.json'
# Woow_cockpit app-settings/VERSIONS: "2.0.4  <sha256>". Upgrading the engine = copy both files again and update
# these two lines together.
ENGINE_VERSION = '2.0.4'
ENGINE_SHA256 = '496c0dfbe182d2e13b663d3f78d11ef37b161eb131ac05338e9551f75a1d16b5'
STUB_SHA256 = '5c7bd0a37490c10aa7caccb4b031130f44470ad69c2fc964aa977aef7e020ee7'

# ---- this package -------------------------------------------------------------------------------------------------
APP = 'woow-cf-tunnel'
# home-relative env file -> the repo file a fresh install starts from
ENV_FILES = {'.config/woow-cf-tunnel/woow-cf-tunnel.env': 'config/woow-cf-tunnel.env.example'}
ENV = '.config/woow-cf-tunnel/woow-cf-tunnel.env'
# one apply per entry: (field values to set, {home-relative env file: {KEY: expected text}}, confirm keys)
# 記錄等級 restarts the tunnel (scripts/upgrade.sh), so it carries confirm_change.
INSTALL_CASE = ({'log_level': 'debug'}, {ENV: {'CF_LOGLEVEL': 'debug'}}, ['log_level'])
RUNTIME_CASE = None      # the container never reads the env file: every setting is rendered into the unit
SECRET_CASE = None       # the tunnel token is app state on the data volume, set in the app's own GUI
# The package-relative installer argv the background run executes for INSTALL_CASE (after the engine's own handling).
INSTALL_ARGV = ['scripts/settings-apply.sh']
# Units the fake systemctl reports as loaded and running (try-restart only touches those).
RUNNING_UNITS = []
# -------------------------------------------------------------------------------------------------------------------

FAKE_SECRET = 'fake-value-for-tests-7f3a'  # never a real credential; must never show up in argv, logs or state

SHIM = r'''#!{python} -I
"""Fake {tool} for tests/test_app_settings.py: records argv (never stdin), answers from $SHIM_STATE."""
import json, os, sys
tool, argv = {tool!r}, sys.argv[1:]
data = sys.stdin.read() if (tool == 'podman' and argv[:2] == ['secret', 'create']) else ''
with open(os.environ['SHIM_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps({{'tool': tool, 'argv': argv, 'stdin_len': len(data)}}) + '\n')
with open(os.environ['SHIM_STATE'], encoding='utf-8') as handle:
    state = json.load(handle)
if tool == 'systemctl':
    unit = argv[-1] if argv else ''
    if 'is-active' in argv:
        sys.exit(0 if unit in state['active'] else 3)
    if 'show' in argv:
        if '--property=LoadState' in argv and '--property=ActiveState' in argv:
            if state.get('show_exit'):
                sys.exit(state['show_exit'])
            unit = argv[argv.index('show') + 1]
            active = unit in state['active']
            print('LoadState=' + ('loaded' if active else 'not-found'))
            print('ActiveState=' + ('active' if active else 'inactive'))
            sys.exit(0)
        if '--property=LoadState' in argv:
            print('loaded' if unit in state['loaded'] else 'not-found')
        elif '--property=ActiveState' in argv:
            print('active' if unit in state['active'] else 'inactive')
        sys.exit(0)
    sys.exit(0)
if tool == 'podman' and argv[:2] == ['secret', 'inspect']:
    labels = state['secrets'].get(argv[-1])
    if labels is None:
        print('Error: no secret with name or id: no such secret', file=sys.stderr)
        sys.exit(125)
    print(json.dumps([{{'Spec': {{'Name': argv[-1], 'Labels': labels}}}}]))
    sys.exit(0)
if tool == 'podman' and argv[:2] == ['secret', 'create']:
    labels, rest, i = {{}}, argv[2:], 0
    while i < len(rest):
        if rest[i] == '--label':
            key, _, value = rest[i + 1].partition('=')
            labels[key] = value
            i += 2
        elif rest[i].startswith('--'):
            i += 1
        else:
            break
    state['secrets'][rest[i]] = labels
    with open(os.environ['SHIM_STATE'], 'w', encoding='utf-8') as handle:
        json.dump(state, handle)
    sys.exit(0 if data else 1)
sys.exit(0)
'''

RECORDER_SH = '''#!/bin/bash
# Recorder standing in for a package script in tests/test_app_settings.py.
{
  printf 'SCRIPT=%s\\n' "$0"
  printf 'CHANGES=%s\\n' "${WOOW_SETTINGS_CHANGES-}"
  if (($#)); then printf 'ARG=%s\\n' "$@"; fi
  printf 'END\\n'
} >>"$RECORD_FILE"
exit "${RECORDER_EXIT:-0}"
'''

RECORDER_PY = '''import os, sys
with open(os.environ['RECORD_FILE'], 'a', encoding='utf-8') as out:
    out.write('SCRIPT=%s\\nCHANGES=%s\\n' % (sys.argv[0], os.environ.get('WOOW_SETTINGS_CHANGES', '')))
    out.write(''.join('ARG=%s\\n' % arg for arg in sys.argv[1:]) + 'END\\n')
sys.exit(int(os.environ.get('RECORDER_EXIT', '0')))
'''


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_engine():
    spec = importlib.util.spec_from_file_location('woow_app_settings_under_test', ENGINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def records(path):
    """[{'script', 'changes', 'args'}] written by the recorders."""
    out, current = [], None
    if not Path(path).exists():
        return out
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        key, _, value = line.partition('=')
        if key == 'SCRIPT':
            current = {'script': value, 'changes': '', 'args': []}
        elif key == 'CHANGES':
            current['changes'] = value
        elif key == 'ARG':
            current['args'].append(value)
        elif line == 'END':
            out.append(current)
    return out


class Sandbox:
    """A throwaway HOME with the example env files, fake tools on PATH and an optional copy of the package."""

    def __init__(self, test, *, installed=True, fake_package=False):
        self.root = Path(tempfile.mkdtemp(prefix='app-settings-test.'))
        test.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / 'home'
        self.bin = self.root / 'bin'
        self.log = self.root / 'shim.log'
        self.state = self.root / 'shim-state.json'
        self.record = self.root / 'record.txt'
        self.bin.mkdir(parents=True)
        for tool in ('systemctl', 'systemd-run', 'podman'):
            path = self.bin / tool
            path.write_text(SHIM.format(python=sys.executable, tool=tool), encoding='utf-8')
            path.chmod(0o755)
        self.write_state(active=list(RUNNING_UNITS), loaded=list(RUNNING_UNITS), secrets={})
        for rel, example in ENV_FILES.items():
            target = self.home / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / example, target)
            target.chmod(0o600)
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        if installed:
            quadlet = self.home / '.local/state/woow-quadlet' / manifest.get('quadlet_app', manifest['app'])
            quadlet.mkdir(parents=True)
            (quadlet / 'manifest').write_text('installed by the test\n', encoding='utf-8')
        self.package = REPO
        if fake_package:
            self.package = self.root / 'package'
            self.copy_package(manifest)

    def write_state(self, **state):
        self.state.write_text(json.dumps(state), encoding='utf-8')

    def copy_package(self, manifest):
        """The engine, stub, manifest and documents of the package; every script the manifest runs is a recorder."""
        for rel in ('scripts/settings.py', 'scripts/lib/woow_app_settings.py', 'config/settings.json'):
            (self.package / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.package / rel)
        for rel in list(manifest.get('docs', {}).values()) + [v for s in manifest.get('version', [])
                                                                for k, v in s.items() if k != 'git']:
            if not rel.startswith('https://') and (REPO / rel).is_file():
                (self.package / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / rel, self.package / rel)
        scripts = [manifest['install']['argv'][0]] if 'install' in manifest else []
        scripts += [action['argv'][0] for action in manifest.get('actions', [])]
        for rel in scripts:
            path = self.package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(RECORDER_PY if rel.endswith('.py') else RECORDER_SH, encoding='utf-8')
            path.chmod(0o755)

    def env(self, **extra):
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin', 'LANG': 'C.UTF-8',
               'SHIM_LOG': str(self.log), 'SHIM_STATE': str(self.state), 'RECORD_FILE': str(self.record),
               'XDG_RUNTIME_DIR': str(self.root / 'run')}
        env.update(extra)
        return env

    def settings(self, *args, stdin=None, **extra):
        """(exit code, the last stdout line as JSON, the whole stdout) of scripts/settings.py."""
        result = subprocess.run([sys.executable, '-I', str(self.package / 'scripts/settings.py'), *args],
                                input=(stdin if stdin is not None else '').encode('utf-8'), capture_output=True,
                                env=self.env(**extra), cwd=str(self.root), timeout=120)
        out = result.stdout.decode('utf-8')
        lines = out.strip().splitlines()
        return result.returncode, (json.loads(lines[-1]) if lines else None), out + result.stderr.decode('utf-8')

    def run_background(self, **extra):
        """What the transient unit runs: <python> -I <engine> run."""
        result = subprocess.run([sys.executable, '-I', str(self.package / 'scripts/lib/woow_app_settings.py'),
                                 'run'], stdin=subprocess.DEVNULL, capture_output=True, env=self.env(**extra),
                                cwd=str(self.root), timeout=300)
        lines = result.stdout.decode('utf-8').strip().splitlines()
        return result.returncode, (json.loads(lines[-1]) if lines else None)

    def calls(self, tool=None):
        if not self.log.exists():
            return []
        entries = [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]
        return [entry for entry in entries if tool is None or entry['tool'] == tool]

    def env_text(self, rel):
        return (self.home / rel).read_text(encoding='utf-8')

    def everything_written(self):
        """Every byte the commands left behind: shim log, recorder output, state dir, env files."""
        chunks = [self.log, self.record]
        chunks += [p for p in (self.home / '.local/state').rglob('*') if p.is_file()]
        chunks += [self.home / rel for rel in ENV_FILES]
        return '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in chunks if p.is_file())


def apply_request(values, confirm=()):
    return json.dumps({'set': values, 'confirm': list(confirm)})


def env_value(text, key):
    value = None
    for line in text.splitlines():
        if line.startswith(key + '='):
            value = line[len(key) + 1:]
    return value


class EngineFiles(unittest.TestCase):
    def test_engine_is_the_released_version(self):
        self.assertEqual(sha256(ENGINE), ENGINE_SHA256, 'scripts/lib/woow_app_settings.py is not the released '
                         f'engine {ENGINE_VERSION}: copy it again from Woow_cockpit app-settings/, do not edit it')
        self.assertIn(f"ENGINE_VERSION = '{ENGINE_VERSION}'", ENGINE.read_text(encoding='utf-8'))

    def test_stub_is_unchanged(self):
        self.assertEqual(sha256(STUB), STUB_SHA256, 'scripts/settings.py must be Woow_cockpit settings-stub.py as is')
        self.assertTrue(os.access(STUB, os.X_OK), 'scripts/settings.py must be executable')

    def test_manifest_passes_the_engine_validation(self):
        engine = load_engine()
        data = engine.strict_json(MANIFEST.read_text(encoding='utf-8'))
        manifest = engine.validate_manifest(data)  # raises Refusal('manifest-invalid', ...) on any problem
        self.assertEqual(manifest['app'], APP)
        for name in ('guide', 'changelog'):
            self.assertIn(name, manifest['docs'], f'docs.{name} is missing')
            self.assertTrue((REPO / manifest['docs'][name]).is_file(), manifest['docs'][name])
        self.assertTrue(manifest['docs'].get('homepage', '').startswith('https://github.com/WOOWTECH/'))
        for field in manifest['fields']:
            self.assertTrue(field['description'], f'{field["key"]} has no description')
        for rel in ([manifest['install']['argv'][0]] if manifest['install'] else []) + \
                [action['argv'][0] for action in manifest['actions']]:
            self.assertTrue((REPO / rel).is_file(), f'{rel} (run by the manifest) is missing')


class Commands(unittest.TestCase):
    def test_get_in_a_fresh_home(self):
        box = Sandbox(self, installed=False)
        code, answer, out = box.settings('get')
        self.assertEqual(code, 0, out)
        self.assertTrue(answer['ok'], answer)
        self.assertEqual((answer['schema'], answer['engine'], answer['app']), (2, ENGINE_VERSION, APP))
        self.assertEqual(answer.get('problems', {}), {}, 'the example env file has values the manifest refuses')
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        self.assertEqual([f['key'] for f in answer['fields']], [f['key'] for f in manifest['fields']])
        self.assertEqual(set(answer['values']), {f['key'] for f in manifest['fields']})
        for field in manifest['fields']:
            if field['type'] == 'password':
                self.assertEqual(answer['values'][field['key']], {'set': False}, field['key'])
        self.assertTrue(answer['package_version'], 'no package version found')
        self.assertEqual(set(answer['docs']), {'guide', 'changelog', 'homepage'})
        self.assertEqual(answer['apply']['state'], 'idle')
        for name in ('guide', 'changelog'):
            code, doc, out = box.settings('doc', name)
            self.assertEqual(code, 0, out)
            self.assertTrue(doc['ok'] and doc['markdown'].strip(), name)
        # get never touches systemd-run, never creates or reads a secret value
        self.assertEqual(box.calls('systemd-run'), [])
        self.assertFalse([c for c in box.calls('podman') if c['argv'][:2] == ['secret', 'create']])

    def test_get_without_an_install(self):
        box = Sandbox(self, installed=False)
        for rel in ENV_FILES:
            (box.home / rel).unlink()
        code, answer, out = box.settings('get')
        self.assertEqual((code, answer['ok'], answer['code']), (1, False, 'not-installed'), out)

    def _apply(self, box, case):
        values, expected, confirm = case
        code, answer, out = box.settings('apply', stdin=apply_request(values, confirm))
        self.assertEqual(code, 0, out)
        self.assertTrue(answer['ok'] and answer['started'], answer)
        self.assertEqual(sorted(answer['changes']), sorted(values))
        for rel, keys in expected.items():
            text = box.env_text(rel)
            for key, value in keys.items():
                self.assertEqual(env_value(text, key), value, f'{rel}: {key}')
            self.assertEqual(stat.S_IMODE((box.home / rel).stat().st_mode), 0o600, rel)
        runs = box.calls('systemd-run')
        self.assertEqual(len(runs), 1, runs)
        manifest = json.loads((box.package / 'config/settings.json').read_text(encoding='utf-8'))
        argv = runs[0]['argv']
        self.assertEqual(argv[:5], ['--user', '--quiet', '--collect', f'--unit={APP}-settings-apply.service',
                                    f'--property=RuntimeMaxSec={manifest.get("apply_timeout", 1800)}'])
        self.assertTrue(argv[5].startswith(f'--description=Apply {APP} settings ('), argv)
        self.assertEqual(argv[6:], ['--', sys.executable, '-I',
                                    str((box.package / 'scripts/lib/woow_app_settings.py').resolve()), 'run'])
        return answer

    @unittest.skipIf(INSTALL_CASE is None, 'no install field')
    def test_apply_an_install_field(self):
        box = Sandbox(self)
        answer = self._apply(box, INSTALL_CASE)
        self.assertTrue(answer['install'])

    @unittest.skipIf(RUNTIME_CASE is None, 'no runtime field')
    def test_apply_a_runtime_field(self):
        box = Sandbox(self)
        answer = self._apply(box, RUNTIME_CASE)
        self.assertFalse(answer['install'])
        self.assertTrue(answer['restart'])

    @unittest.skipIf(SECRET_CASE is None, 'no podman secret field')
    def test_a_secret_goes_to_podman_on_stdin_only(self):
        key, name = SECRET_CASE
        box = Sandbox(self)
        code, answer, out = box.settings('apply', stdin=apply_request({key: FAKE_SECRET}, self._confirm(key)))
        self.assertEqual(code, 0, out)
        creates = [c for c in box.calls('podman') if c['argv'][:2] == ['secret', 'create']]
        self.assertEqual(len(creates), 1, creates)
        self.assertEqual(creates[0]['argv'][-2:], [name, '-'])
        self.assertIn(f'io.woowtech.app={APP}', creates[0]['argv'])
        self.assertEqual(creates[0]['stdin_len'], len(FAKE_SECRET))
        self.assertNotIn(FAKE_SECRET, out)
        self.assertNotIn(FAKE_SECRET, box.everything_written())
        code, answer, out = box.settings('get')
        self.assertEqual(answer['values'][key], {'set': True}, out)
        # clearing never deletes the secret: it becomes a new placeholder, which get reports as not set
        if self._field(key).get('clearable'):
            code, answer, out = box.settings('apply', stdin=json.dumps({'clear': [key], 'confirm': self._confirm(key)}))
            self.assertEqual(code, 0, out)
            code, answer, out = box.settings('get')
            self.assertEqual(answer['values'][key], {'set': False}, out)

    @unittest.skipIf(INSTALL_CASE is None, 'no install field')
    def test_the_background_run_executes_the_installer(self):
        box = Sandbox(self, fake_package=True)
        self._apply(box, INSTALL_CASE)
        code, answer = box.run_background()
        self.assertEqual((code, answer['state']), (0, 'succeeded'), answer)
        runs = records(box.record)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual(Path(runs[0]['script']).resolve(), (box.package / INSTALL_ARGV[0]).resolve())
        self.assertEqual(runs[0]['args'], INSTALL_ARGV[1:])
        self.assertEqual(sorted(runs[0]['changes'].split(',')), sorted(INSTALL_CASE[0]))
        code, answer, out = box.settings('get')
        self.assertEqual(answer['apply']['state'], 'succeeded', out)

    @unittest.skipIf(RUNTIME_CASE is None, 'no runtime field')
    def test_the_background_run_restarts_only_running_declared_units(self):
        box = Sandbox(self, fake_package=True)
        answer = self._apply(box, RUNTIME_CASE)
        code, result = box.run_background()
        self.assertEqual((code, result['state']), (0, 'succeeded'), result)
        restarts = [c['argv'] for c in box.calls('systemctl') if 'try-restart' in c['argv']]
        expected = [u for u in answer['restart'] if u in RUNNING_UNITS]
        self.assertEqual(restarts, [['--user', 'try-restart', *expected]] if expected else [])
        self.assertFalse([c for c in box.calls('systemctl') if {'start', 'restart'} & set(c['argv'])],
                         'the engine must never start or restart, only try-restart')

    def _field(self, key):
        return next(f for f in json.loads(MANIFEST.read_text(encoding='utf-8'))['fields'] if f['key'] == key)

    def _confirm(self, key):
        return [key] if 'confirm_change' in self._field(key) else []



# ---- woow-cf-tunnel specifics ---------------------------------------------------------------------------------------
SETTINGS_APPLY = REPO / 'scripts/settings-apply.sh'
FAKE_SYSTEMCTL = """#!/bin/bash
# Fake systemctl for tests/test_app_settings.py: every unit is in $UNIT_STATE.
printf '%s\\n' "$*" >>"$SYSTEMCTL_LOG"
echo "$UNIT_STATE"
[[ $UNIT_STATE == active ]]
"""


class LogLevelField(unittest.TestCase):
    """記錄等級: CF_LOGLEVEL, rendered into the unit, applied by scripts/settings-apply.sh."""

    def test_a_change_needs_the_confirmation(self):
        # The tunnel may carry the owner's own SSH or Cockpit session: the page has to ask first.
        box = Sandbox(self)
        before = box.env_text(ENV)
        code, answer, out = box.settings('apply', stdin=apply_request({'log_level': 'debug'}))
        self.assertEqual((code, answer['code'], answer.get('field')), (1, 'confirm-required', 'log_level'), out)
        self.assertEqual(box.env_text(ENV), before)
        self.assertEqual(box.calls('systemd-run'), [])

    def test_an_env_file_from_before_the_setting_reads_info(self):
        box = Sandbox(self)
        path = box.home / ENV
        kept = [line for line in path.read_text(encoding='utf-8').splitlines(True)
                if not line.startswith('CF_LOGLEVEL=')]
        path.write_text(''.join(kept), encoding='utf-8')
        code, answer, out = box.settings('get')
        self.assertEqual(code, 0, out)
        self.assertEqual(answer['values']['log_level'], 'info')
        self.assertNotIn('problems', answer)

    def test_only_cloudflared_levels_are_accepted(self):
        box = Sandbox(self)
        code, answer, out = box.settings('apply', stdin=apply_request({'log_level': 'trace'}, ['log_level']))
        self.assertEqual((code, answer['code']), (1, 'not-an-option'), out)
        field = json.loads(MANIFEST.read_text(encoding='utf-8'))['fields'][0]
        self.assertEqual([option['value'] for option in field['options']], ['debug', 'info', 'warn', 'error', 'fatal'])
        # the same list scripts/render-args.sh lets into the unit (and backend LogLevel accepts)
        self.assertIn("'debug|info|warn|error|fatal'", (REPO / 'scripts/render-args.sh').read_text(encoding='utf-8'))

    def test_the_key_reaches_the_unit(self):
        self.assertEqual(env_value((REPO / 'config/woow-cf-tunnel.env.example').read_text(encoding='utf-8'),
                                   'CF_LOGLEVEL'), 'info')
        self.assertIn('Environment=CF_LOGLEVEL=@@CF_LOGLEVEL@@',
                      (REPO / 'quadlet/woow-cf-tunnel.container').read_text(encoding='utf-8').splitlines())
        self.assertIn('CF_LOGLEVEL', (REPO / 'quadlet/render-vars').read_text(encoding='utf-8').split())

    def test_install_records_the_package_dir(self):
        text = (REPO / 'scripts/install.sh').read_text(encoding='utf-8')
        self.assertIn('package-dir', text)
        self.assertIn('((dry)) || record_package_dir', text)


class SettingsApplyScript(unittest.TestCase):
    """scripts/settings-apply.sh (install.argv) picks the package's own apply path. Its neighbours are recorders
    here; tests/harness runs it against the real install.sh and upgrade.sh with mocked podman and systemd."""

    def run_apply(self, state, *, installed=True, args=()):
        root = Path(tempfile.mkdtemp(prefix='settings-apply-test.'))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        scripts, bindir, home = root / 'scripts', root / 'bin', root / 'home'
        for directory in (scripts, bindir, home):
            directory.mkdir(parents=True)
        shutil.copy2(SETTINGS_APPLY, scripts / 'settings-apply.sh')
        for name in ('upgrade.sh', 'install.sh'):
            (scripts / name).write_text(RECORDER_SH, encoding='utf-8')
            (scripts / name).chmod(0o755)
        (bindir / 'systemctl').write_text(FAKE_SYSTEMCTL, encoding='utf-8')
        (bindir / 'systemctl').chmod(0o755)
        if installed:
            quadlet = home / '.config/containers/systemd'
            quadlet.mkdir(parents=True)
            (quadlet / 'woow-cf-tunnel.container').write_text('[Container]\n', encoding='utf-8')
        record = root / 'record.txt'
        env = {'HOME': str(home), 'PATH': f'{bindir}:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'UNIT_STATE': state,
               'SYSTEMCTL_LOG': str(root / 'systemctl.log'), 'RECORD_FILE': str(record),
               'WOOW_SETTINGS_CHANGES': 'log_level'}
        result = subprocess.run(['bash', str(scripts / 'settings-apply.sh'), *args], env=env, capture_output=True,
                                text=True, timeout=60)
        return result, [(Path(r['script']).name, r['args']) for r in records(record)]

    def test_a_running_tunnel_goes_through_upgrade(self):
        for state in ('active', 'activating', 'reloading'):
            result, ran = self.run_apply(state)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(ran, [('upgrade.sh', [])], state)

    def test_a_stopped_tunnel_stays_stopped(self):
        for state in ('inactive', 'failed', ''):
            result, ran = self.run_apply(state)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(ran, [('install.sh', ['--no-start'])], state)

    def test_before_the_first_install_nothing_runs(self):
        result, ran = self.run_apply('inactive', installed=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran, [])
        self.assertIn('not installed yet', result.stdout)

    def test_it_takes_no_options(self):
        result, ran = self.run_apply('active', args=('--allow-dirty',))
        self.assertEqual((result.returncode, ran), (64, []))

if __name__ == '__main__':
    unittest.main(verbosity=2)
