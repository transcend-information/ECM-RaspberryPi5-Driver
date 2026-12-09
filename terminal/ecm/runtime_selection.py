"""Verify runtime candidates independently, before constructing a write plan."""
import os
import re
from pathlib import Path

from . import common, hello_runtime
from .camera_apps import PAIRS, select_applications
from .catalog import select_target


def check_host(runtime, root, runner):
    company = _company_host(runtime, root, runner)
    if not runtime.get('files') or company['ready']:
        return company
    from . import official_runtime
    official = official_runtime.check(runtime, root, runner)
    if not official['deployable']:
        official['reason'] += ' | Shared runtime: ' + company['reason']
    return official


def _company_host(runtime, root, runner):
    root = Path(root)
    def fail(reason):
        return {'ready': False, 'reason': reason, 'changes': []}

    if root == Path('/') and any(os.environ.get(k) for k in runtime['override_variables']):
        return fail('Camera library or IPA environment overrides are active')
    mismatches = []
    for logical, digest in runtime['host_files'].items():
        path = common.mapped(root, logical)
        if not path.is_file() or common.sha256(path) != digest:
            mismatches.append(logical)
    if mismatches:
        return fail('Missing or changed system files: ' + ', '.join(mismatches))
    if any(os.path.lexists(common.mapped(root, p)) for p in runtime['must_be_absent']):
        return fail('Unexpected signature for the verified IPA proxy configuration')
    if runtime.get('requires_setpriv', True) and not os.access(common.mapped(root, '/usr/bin/setpriv'), os.X_OK):
        return fail('Missing setpriv for verified IPA worker cleanup')
    if root != Path('/') and runner is common.run:
        return fail('No fixture ABI observations')
    for elf in runtime['check_elf']:
        result = runner(['ldd', '-r', str(common.mapped(root, elf))], timeout=15)
        output = result['stdout'] + '\n' + result['stderr']
        if (result['returncode'] != 0 or result.get('truncated') or result.get('timed_out')
                or 'not found' in output or 'undefined symbol:' in output):
            return fail('ABI dependency check failed: ' + elf)
        if elf == runtime['hello']:
            for soname, logical in runtime['resolved'].items():
                found = re.search(r'^\s*' + re.escape(soname) + r'\s+=>\s+(/\S+)', output, re.M)
                if not found or common.mapped(root, found[1]).resolve() != common.mapped(root, logical).resolve():
                    return fail('Unexpected system library resolution: ' + soname)
    result = runner([str(common.mapped(root, runtime['hello'])), '--version'], timeout=15)
    if result['returncode'] or not all(v in result['stdout'] + result['stderr'] for v in runtime['version_strings']):
        return fail('System hello reports a different application or library build')
    return {'ready': True, 'reason': runtime.get('description', 'Installed system ABI, dual-helper IPA, worker and tuning verified'),
            'changes': [], 'applications': [runtime['hello']], 'soname': runtime['app_soname']}


def optional_still(runtime, reader, root, runner):
    path = str(Path(runtime['hello']).with_name('rpicam-still'))
    if not reader.exists(path) or (Path(root) != Path('/') and runner is common.run):
        return None
    exe = str(common.mapped(root, path))
    probe = runner(['ldd', '-r', exe], timeout=12)
    output = probe['stdout'] + '\n' + probe['stderr']
    if probe['returncode'] or 'not found' in output or 'undefined symbol:' in output:
        return None
    for soname, logical in runtime['resolved'].items():
        found = re.search(r'^\s*' + re.escape(soname) + r'\s+=>\s+(/\S+)', output, re.M)
        if not found or common.mapped(root, found[1]).resolve() != common.mapped(root, logical).resolve():
            return None
    version = runner([exe, '--version'], timeout=8)
    if version['returncode'] or not all(v in version['stdout']+version['stderr'] for v in runtime['version_strings']):
        return None
    return path


def compatibility_apps(runtime, reader, root, runner):
    if Path(root) != Path('/') and runner is common.run:
        return select_applications(reader.exists)
    for pair in PAIRS:
        if all(reader.exists(path) for path in pair.values()):
            for path in pair.values():
                result = runner(['ldd', str(common.mapped(root, path))], timeout=10)
                if not re.search(r'^\s*' + re.escape(runtime['app_soname']) + r'\s+=>', result['stdout'], re.M):
                    break
            else:
                return dict(pair)
    return select_applications(reader.exists)


def candidates(bundle, catalog, kernel, sensor, inspect, *, installed_only=False, root=Path('/'), runner=common.run):
    from .deploy import _runtime_check, _staged_runtime, sony_conflict
    conflicting = sensor=='imx675' and sony_conflict(root,kernel)
    rows = []
    for spec in catalog['manager']['runtimes']:
        if kernel not in spec['kernels'] or sensor not in spec['sensors']:
            continue
        row = {'id': spec['id'], 'label': spec['label'], 'kind': 'System' if 'host' in spec else 'Compatibility',
               'ready': False, 'installed': False, 'verification_scope': spec.get('validation')}
        try:
            view = select_target(catalog, kernel, spec['id'], sensor=sensor)
            from .manifest import verify_choice
            verify_choice(bundle, view, sensor)
            report = inspect(view, sensor, 'check')
            actual = report['actual']
            if actual['kernel'] != kernel or actual.get('architecture') != view['baseline']['architecture']:
                raise ValueError('Host kernel or architecture differs')
            if actual.get('runtime_override_names'):
                raise ValueError('Resolve camera environment overrides before selecting this stack')
            if spec.get('host'):
                result = actual['host_runtime']
                if not result['ready']:
                    raise ValueError(result['reason'])
                row.update(ready=True, installed=True, reason=result['reason'])
            elif actual.get('runtime_payload_matches'):
                _runtime_check(view, report, root, runner)
                row.update(ready=True, installed=True, reason='Installed ABI, hello/still pair and payload verified')
            elif installed_only:
                raise ValueError('Bundled runtime is not active and verified')
            else:
                with _staged_runtime(bundle, view) as stage:
                    _runtime_check(view, report, root, runner, stage)
                row.update(ready=True, reason='Bundled payload and staged ABI verified; installation required')
            if conflicting and view['profiles'][sensor].get('of_compatible') == 'sony,imx675':
                row['alias_conflict'] = 'sony_starvis2 matches the target OF alias.'
            row['app'] = actual.get('app')
            if spec['id'] == hello_runtime.CHOICE and row['installed'] and root == Path('/'):
                row['private_preview'] = bool(hello_runtime.checked_environment(bundle, catalog, view, row['app']))
            row['app_version'] = actual.get('app_version')
            row['libcamera_version'] = actual.get('libcamera_version')
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            row['reason'] = str(exc)
        if not row['ready'] and 'complete camera application pair' in row['reason']:
            row['reason'] += '. Install a matching hello/still pair, then recheck this version.'
        rows.append(row)
    return rows


def choose(rows, policy):
    if policy == 'auto':
        return next((row for row in rows if row['ready']), None)
    return next((row for row in rows if row['id'] == policy and row['ready']), None)
