"""Explicit binary deployment, boot selection and reversible transactions.

No reboot, module load/unload, camera stream, package install or network access.
An alternate root is only a Python fixture facility; it must never be a CLI flag.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import struct
import tempfile
import uuid

from . import common, manifest as manifests, transaction

STATE = '/var/lib/transcend-ecm/state.json'
RECEIPTS = '/var/lib/transcend-ecm/receipts'
BACKUPS = '/var/backups/ecm-terminal'
LOCK = '/var/lib/transcend-ecm/.operation.lock'
ACTIONS = {'install', 'switch', 'runtime'}


def _fixture(root):
    return Path(root) != Path('/')


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _observe(entry, root):
    path = common.mapped(root, entry['target'])
    if path.is_symlink():
        return {'kind': 'symlink', 'link': os.readlink(path)}
    if path.is_file():
        return {'kind': 'file', 'sha256': common.sha256(path)}
    return {'kind': 'absent' if not path.exists() else 'other'}


def _matches(entry, root):
    value = _observe(entry, root)
    if 'source_symlink' in entry:
        path = common.mapped(root, entry['target'])
        return (value == {'kind': 'symlink', 'link': entry['source_symlink']} and
                path.is_file() and common.sha256(path) == entry['sha256'])
    if 'content' in entry:
        return value == {'kind': 'file', 'sha256': hashlib.sha256(entry['content'].encode()).hexdigest()}
    return value == {'kind': 'file', 'sha256': entry['sha256']}


def _entry(bundle, entry, component):
    item = dict(entry, component=component)
    if 'source' in item:
        item['source'] = str((Path(bundle) / item['source']).absolute())
    return item


def _issue(code, text, stages):
    parts = text.split('／', 1)
    return common.issue('BLOCK', code, parts[0], parts[-1], stages=stages)


def _override(profile):
    # kmod depmod.d kernel patterns are POSIX ERE, not literal strings.
    kernel = ''.join('\\' + c if c in r'.^$*+?{}[]\|()' else c for c in profile['kernel'])
    return {'target': '/etc/depmod.d/transcend-ecm-' + profile['module_name'] + '.conf',
            'content': '# Transcend ECM: exact validated kernel only\n'
                       'override ' + profile['module_name'] + ' ^' + kernel + '$ updates/transcend\n',
            'mode': 0o644, 'component': 'module-index'}


def _loaded_matches(profile, loaded):
    """Legacy binaries may omit MODULE_VERSION only under an explicit policy."""
    source_version = profile.get('module_srcversion')
    if not source_version or loaded.get('loaded_srcversion') != source_version:
        return False
    version = profile.get('module_version')
    if profile.get('version_policy') == 'srcversion_and_payload' and version is None:
        return loaded.get('loaded_version') in (None, '')
    return bool(version) and loaded.get('loaded_version') == version


def make_plan(bundle, manifest, sensor, action, snapshot, root=Path('/')):
    """Return a complete read-only proposal, including blockers and preimages."""
    if action not in ACTIONS or sensor not in manifest['profiles']:
        raise ValueError('Unknown action or profile')
    root = Path(root).resolve()
    profile = manifest['profiles'][sensor]
    runtime = manifest['runtime']
    findings = list(snapshot.get('findings', []))
    entries, changes, config_files = [], [], []
    if action in {'install', 'switch'} and not profile.get('available'):
        findings.append(_issue('PROFILE_UNAVAILABLE', '此相機尚未開放安裝／This profile is unavailable.', ['install', 'switch']))
    if action in {'install', 'switch'}:
        actual = snapshot.get('actual', {})
        if actual.get('kernel') != profile.get('kernel'):
            findings.append(_issue('KERNEL_NO_BINARY', 'Kernel 沒有匹配成品／No matching kernel binary.', ['install', 'switch']))
        if actual.get('architecture') != profile.get('architecture'):
            findings.append(_issue('ARCHITECTURE_MISMATCH', '架構不符／Architecture mismatch.', ['install', 'switch']))
        if not str(actual.get('model', '')).startswith(manifest['baseline']['model_prefix']):
            findings.append(_issue('MODEL_UNSUPPORTED', '機型不符／Unsupported board model.', ['install', 'switch']))
    if action == 'runtime' and snapshot.get('actual', {}).get('architecture') != manifest['baseline']['architecture']:
        findings.append(_issue('RUNTIME_ARCHITECTURE_MISMATCH', '影像配套架構不符／Runtime architecture mismatch.', ['runtime']))
    driver = [_entry(bundle, x, 'driver') for x in profile.get('files', [])]
    runtime_entries = [_entry(bundle, x, 'runtime') for x in runtime.get('files', [])]
    runtime_ok = bool(runtime_entries) and all(_matches(x, root) for x in runtime_entries)
    if sensor not in runtime.get('supported_profiles', []):
        findings.append(_issue('RUNTIME_PROFILE_UNSUPPORTED', '影像配套不支援此相機／Runtime does not support this profile.', list(ACTIONS)))
    if action in {'install', 'runtime'} and not runtime_ok and not runtime.get('available'):
        findings.append(_issue('RUNTIME_UNAVAILABLE', '沒有可部署的影像配套／No deployable runtime.', ['install', 'runtime']))
    if action == 'runtime':
        loaded = snapshot.get('module', {})
        present = loaded.get('loaded_version') or loaded.get('loaded_srcversion') or loaded.get('bindings')
        if present and not _loaded_matches(profile, loaded):
            findings.append(_issue('RUNTIME_DRIVER_COMPATIBILITY', '目前 Driver 未確認相容，請使用完整安裝／Loaded driver compatibility is unconfirmed; use full installation.', ['runtime']))
        live = snapshot.get('boot', {}).get('live_sensor', [])
        for name in live:
            if name in manifest['profiles'] and name not in runtime.get('supported_profiles', []):
                findings.append(_issue('ACTIVE_PROFILE_RUNTIME_CONFLICT', '執行中的相機不在配套支援範圍／Active sensor not supported by runtime.', ['runtime']))
    candidates = []
    if action == 'install':
        candidates.extend(driver + [_override(profile)] if profile.get('available') else [])
    if action in {'install', 'runtime'} and not runtime_ok:
        candidates.extend(runtime_entries)
    if action == 'switch':
        if not driver or not all(_matches(x, root) for x in driver) or not _matches(_override(profile), root):
            findings.append(_issue('SWITCH_NEEDS_INSTALL', '目標成品或索引設定不完整，請先安裝／Install the complete target profile first.', ['switch']))
        if not runtime_ok:
            findings.append(_issue('SWITCH_NEEDS_RUNTIME', '影像配套不匹配，請先修復／Repair runtime before switching.', ['switch']))
    for item in candidates:
        item['before'] = _observe(item, root)
        if not _matches(item, root):
            entries.append(item)
            changes.append({'component': item['component'], 'target': item['target'], 'operation': 'replace' if item['before']['kind'] != 'absent' else 'create'})
    if action in {'install', 'switch'} and profile.get('available'):
        try:
            cfg = common.mapped(root, '/boot/firmware/config.txt')
            result = transaction.plan_config(cfg, profile['overlay_name'])
            for item in result['files']:
                physical = Path(item['target'])
                target = '/' + physical.relative_to(root).as_posix() if _fixture(root) else str(physical)
                planned = dict(item, target=target, mode=0o644, component='boot')
                planned['before'] = _observe(planned, root)
                entries.append(planned)
                config_files.append(planned)
                changes.append({'component': 'boot', 'target': target, 'operation': 'replace'})
        except (OSError, ValueError) as exc:
            findings.append(_issue('BOOT_CONFIG_REVIEW', '開機設定需確認／Boot configuration needs review: ' + str(exc), ['install', 'switch']))
    if snapshot.get('busy') and action in {'install', 'runtime'}:
        findings.append(_issue('CAMERA_BUSY', '請先關閉相機程式／Close camera applications first.', ['install', 'runtime']))
    # Environment stages name actions; internal labels cover explicit dependencies.
    stages = {'runtime'} if action == 'runtime' else {action, 'driver', 'boot', 'runtime'}
    blocked = any(f.get('severity') == 'BLOCK' and (not f.get('stages') or bool(stages.intersection(f['stages']))) for f in findings)
    before_files = [{'target': x['target'], 'observed': _observe(x, root)} for x in driver + runtime_entries]
    plan = {'schema_version': 1, 'release_id': manifest['release_id'], 'sensor': sensor,
            'action': action, 'entries': entries, 'config_files': config_files,
            'findings': findings, 'changes': changes, 'blocked': blocked,
            'needs_reboot': (any(e['component'] in {'driver', 'boot', 'module-index'} for e in entries) or
                             (action != 'runtime' and (not _loaded_matches(profile, snapshot.get('module', {})) or
                              snapshot.get('boot', {}).get('live_frequency_hz') != [profile.get('link_frequency_hz')]))),
            'runtime_retained': runtime_ok, 'kernel': snapshot.get('actual', {}).get('kernel'),
            'before_files': before_files, 'actual': snapshot.get('actual', {}),
            'manifest_sha256': common.sha256(Path(bundle) / 'manifest.json')}
    plan['fingerprint'] = _fingerprint(plan)
    return plan


def _fingerprint(plan):
    return _digest({key: plan[key] for key in ('release_id', 'sensor', 'action', 'entries', 'before_files', 'actual', 'manifest_sha256')})


def _inspect(manifest, sensor, action, root, runner):
    from .environment import inspect_environment
    return inspect_environment(manifest, sensor, action, root=root, runner=runner)


def _run(runner, args, **kwargs):
    result = runner([str(x) for x in args], **kwargs)
    if (result.get('returncode') != 0 or result.get('timed_out') or result.get('missing') or
            result.get('truncated') or result.get('cleanup_incomplete')):
        raise RuntimeError('Check failed: ' + ' '.join(str(x) for x in args) + ': ' + result.get('stderr', '')[-2000:])
    return result.get('stdout', '')


def _require_root(root, runner):
    if _fixture(root):
        if runner is common.run:
            raise PermissionError('Fixture deployments require an explicit fake runner')
        if not Path(root).is_absolute() or Path(root).is_symlink():
            raise ValueError('Fixture root must be a regular absolute directory')
        return
    if platform.system() != 'Linux' or not hasattr(os, 'geteuid') or os.geteuid() != 0:
        raise PermissionError('Real deployment requires Linux root')


def _not_busy(runner):
    output = _run(runner, ['ps', '-eo', 'comm='])
    if any(re.fullmatch(r'(?:libcamera|rpicam)-(?:hello|still|vid|raw|jpeg)', line.strip()) for line in output.splitlines()):
        raise RuntimeError('Close camera applications before deployment')


def _secure_dir(path, root):
    transaction._check_parents(path)
    if path.is_symlink():
        raise ValueError('Unsafe directory symlink: ' + str(path))
    if not _fixture(root):
        for ancestor in (path, *path.parents):
            if ancestor.exists():
                st = ancestor.stat()
                if not ancestor.is_dir() or st.st_uid != 0 or stat.S_IMODE(st.st_mode) & 0o022:
                    raise PermissionError('Unsafe directory ownership: ' + str(ancestor))
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


@contextmanager
def _lock(root):
    path = common.mapped(root, LOCK)
    _secure_dir(path.parent, root)
    if path.is_symlink():
        raise ValueError('Unsafe lock symlink')
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        if os.name == 'posix':
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            import msvcrt
            os.write(descriptor, b'0')
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        yield
    except BlockingIOError as exc:
        raise RuntimeError('Another ECM operation holds the lock') from exc
    finally:
        os.close(descriptor)


def _fdt_frequency(path):
    data = Path(path).read_bytes()
    if len(data) < 40:
        raise ValueError('Truncated DTBO')
    header = struct.unpack('>10I', data[:40])
    magic, total, start, strings = header[:4]
    end = start + header[9]
    if magic != 0xd00dfeed or total > len(data) or end > total or strings + header[8] > total:
        raise ValueError('Invalid DTBO header')
    result, cursor = [], start
    while cursor + 4 <= end:
        token = struct.unpack_from('>I', data, cursor)[0]
        cursor += 4
        if token == 1:
            stop = data.find(b'\0', cursor, end)
            if stop < 0:
                raise ValueError('Invalid DTBO node')
            cursor = (stop + 4) & ~3
        elif token == 3:
            if cursor + 8 > end:
                raise ValueError('Truncated DTBO property')
            length, nameoff = struct.unpack_from('>II', data, cursor)
            cursor += 8
            namepos = strings + nameoff
            namestop = data.find(b'\0', namepos, strings + header[8])
            if nameoff >= header[8] or namestop < 0 or cursor + length > end:
                raise ValueError('Invalid DTBO property bounds')
            if data[namepos:namestop] == b'link-frequencies':
                if length == 0 or length % 8:
                    raise ValueError('Invalid link frequency size')
                result.extend(struct.unpack('>' + 'Q' * (length // 8), data[cursor:cursor + length]))
            cursor = (cursor + length + 3) & ~3
        elif token == 9:
            return result
        elif token not in (2, 4):
            raise ValueError('Invalid DTBO token')
    raise ValueError('DTBO end token missing')


def _module_precheck(bundle, profile, root, runner):
    module = next(e for e in profile['files'] if e['target'].endswith('.ko.xz'))
    source = Path(bundle) / module['source']
    version = profile.get('module_version')
    if not version and not (version is None and profile.get('version_policy') == 'srcversion_and_payload'):
        raise RuntimeError('Candidate module requires a version or explicit srcversion_and_payload policy')
    if not profile.get('module_srcversion') or not re.fullmatch(r'[0-9a-f]{64}', module.get('sha256', '')):
        raise RuntimeError('Candidate module requires nonempty srcversion and payload SHA256')
    if not source.is_file() or source.is_symlink() or common.sha256(source) != module['sha256']:
        raise RuntimeError('Candidate module payload differs from manifest')
    for field, expected in [('name', profile['module_name']), ('vermagic', profile['kernel']),
                            ('version', version or ''), ('srcversion', profile['module_srcversion'])]:
        actual = _run(runner, ['modinfo', '-F', field, source]).strip()
        if (actual.split()[0] if field == 'vermagic' and actual else actual) != expected:
            raise RuntimeError('Candidate module ' + field + ' differs from manifest')
    dtbo = next(e for e in profile['files'] if e['target'].endswith('.dtbo'))
    if _fdt_frequency(Path(bundle) / dtbo['source']) != [profile['link_frequency_hz']]:
        raise RuntimeError('DTBO frequency differs from validated profile')
    name = profile['module_name']
    modules = common.mapped(root, '/lib/modules/' + profile['kernel'])
    if any(line.rsplit('/', 1)[-1] == name + '.ko' for line in common.read_text(modules / 'modules.builtin').splitlines()):
        raise RuntimeError('Sensor driver is built into the kernel')
    for line in common.read_text(modules / 'modules.alias').splitlines():
        parts = line.split()
        if len(parts) == 3 and name in parts[1] and parts[2] != name:
            raise RuntimeError('Another module claims the same sensor alias: ' + line)
    # modprobe -c includes every kernel alias and commonly exceeds the bounded
    # runner's retained output. Inspect the entire stream, retaining our sensor
    # lines only; a truncated/incomplete stream still fails closed.
    config = _run(runner, ['modprobe', '-c'], stdout_filter=lambda line: name in line)
    for line in config.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] in {'install', 'blacklist', 'softdep', 'options'} and parts[1] == name:
            raise RuntimeError('Existing modprobe rule requires review: ' + line)
        if len(parts) == 3 and parts[0] == 'alias' and name in parts[1] and parts[2] != name:
            raise RuntimeError('Existing alias selects another driver: ' + line)
    boot = common.mapped(root, '/boot/firmware')
    config_plan = transaction.plan_config(boot / 'config.txt', profile['overlay_name'])
    text = '\n'.join(common.read_text(x['target']) for x in config_plan['configuration_files'])
    images = set()
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('initramfs '):
            fields = line.split()
            if len(fields) < 2 or '/' in fields[1] or '..' in fields[1]:
                raise RuntimeError('Unsupported initramfs path')
            images.add(boot / fields[1])
        if re.fullmatch(r'auto_initramfs\s*=\s*1', line):
            images.update(p for p in boot.glob('initramfs*') if p.is_file())
    for image in sorted(images):
        module_pattern = re.compile(r'(^|/)' + re.escape(name) + r'\.ko(?:\.|$)')
        output = _run(runner, ['lsinitramfs', image], timeout=30,
                      stdout_filter=lambda line: bool(module_pattern.search(line)))
        if module_pattern.search(output):
            raise RuntimeError('Initramfs contains a sensor module; rebuild/review it separately before deployment')


def _clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith(('LD_', 'LIBCAMERA_'))}


def _app(snapshot, root):
    actual = snapshot.get('actual', {})
    value = actual.get('app')
    if isinstance(value, dict):
        value = value.get('path')
    if not isinstance(value, str) or not value.startswith('/'):
        raise RuntimeError('No verified camera application path in environment report')
    return common.mapped(root, value)


def _runtime_check(manifest, snapshot, root, runner, stage=None):
    app = _app(snapshot, root)
    env = _clean_env()
    libdir = (Path(stage) / 'usr/local/lib/aarch64-linux-gnu') if stage else common.mapped(root, '/usr/local/lib/aarch64-linux-gnu')
    if stage:
        env['LD_LIBRARY_PATH'] = str(libdir)
        env['LIBCAMERA_IPA_MODULE_PATH'] = str(libdir / 'libcamera/ipa')
        env['LIBCAMERA_IPA_PROXY_PATH'] = str(Path(stage) / 'usr/local/libexec/libcamera')
    for entry in manifest['runtime']['files']:
        target = entry['target']
        # A signature such as ipa_rpi_pisp.so.sign is opaque data, not an ELF.
        # Its hash is still verified with the complete manifest and stage.
        elf_candidate = re.search(r'\.so(?:\.\d+)*$', target) or target.endswith('/raspberrypi_ipa_proxy')
        if 'source' in entry and elf_candidate:
            path = common.mapped(stage or root, target)
            output = _run(runner, ['ldd', path], env=env)
            if 'not found' in output:
                raise RuntimeError('Runtime dependencies missing: ' + target)
    output = _run(runner, ['ldd', app], env=env)
    soname = manifest['runtime'].get('app_soname', 'libcamera.so.0.5')
    for name in (soname, soname.replace('libcamera.so', 'libcamera-base.so', 1)):
        expected = next((entry for entry in manifest['runtime']['files']
                         if entry['target'] == '/usr/local/lib/aarch64-linux-gnu/' + name), None)
        match = re.search(r'^\s*' + re.escape(name) + r'\s+=>\s+(\S+)', output, re.M)
        if expected is None or not match:
            raise RuntimeError('Camera app does not resolve the selected runtime library: ' + name)
        actual_path = Path(match.group(1))
        expected_path = common.mapped(stage or root, expected['target'])
        # Both libraries must resolve to their declared payload (including the
        # symlink chain), not merely any matching SONAME inside /usr/local.
        if (actual_path.resolve() != expected_path.resolve() or not actual_path.is_file() or
                common.sha256(actual_path) != expected['sha256']):
            raise RuntimeError('Camera app runtime library identity differs: ' + name)
    if 'not found' in output:
        raise RuntimeError('Camera app dependencies missing')
    _run(runner, [app, '--version'], env=env)


@contextmanager
def _staged_runtime(bundle, manifest):
    with tempfile.TemporaryDirectory(prefix='transcend-ecm-stage-') as temp:
        stage = Path(temp)
        for entry in manifest['runtime']['files']:
            path = common.mapped(stage, entry['target'])
            path.parent.mkdir(parents=True, exist_ok=True)
            if 'source' in entry:
                shutil.copyfile(Path(bundle) / entry['source'], path)
                os.chmod(path, entry.get('mode', 0o644))
                if common.sha256(path) != entry['sha256']:
                    raise RuntimeError('Staged runtime checksum differs from manifest')
            else:
                os.symlink(entry['source_symlink'], path)
        yield stage


def _refresh(plan, root, runner):
    components = {e['component'] for e in plan['entries']}
    if components.intersection({'driver', 'module-index'}):
        args = ['depmod', '-a', plan['kernel']]
        _run(runner, args, timeout=60)
    if 'runtime' in components:
        _run(runner, ['ldconfig'], timeout=30)


def _module_postcheck(profile, root, runner):
    expected = common.mapped(root, next(e['target'] for e in profile['files'] if e['target'].endswith('.ko.xz')))
    resolved = _run(runner, ['modinfo', '-k', profile['kernel'], '-n', profile['module_name']]).strip()
    if Path(resolved).resolve() != expected.resolve():
        raise RuntimeError('Module index did not select the Transcend module')
    output = _run(runner, ['modprobe', '--show-depends', '--set-version', profile['kernel'], profile['module_name']])
    selected = [Path(line.split()[1]).resolve() for line in output.splitlines() if line.startswith('insmod ') and len(line.split()) >= 2]
    if expected.resolve() not in selected:
        raise RuntimeError('modprobe dry-run did not select the Transcend module')
    devices = common.mapped(root, '/sys/bus/i2c/devices')
    if devices.exists():
        for alias_path in devices.glob('*/modalias'):
            alias = common.read_text(alias_path)
            if profile['sensor'] in alias:
                result = _run(runner, ['modprobe', '--show-depends', '--set-version', profile['kernel'], alias])
                if str(expected) not in result and str(expected.resolve()) not in result:
                    raise RuntimeError('Device modalias does not select the approved module')


def _transaction_entries(plan, root):
    return [dict(e, target=str(common.mapped(root, e['target']))) for e in plan['entries']]


def _allowed(root):
    return [str(common.mapped(root, x)) for x in transaction.DEFAULT_ROOTS] if _fixture(root) else None


def _receipt_files(bundle, manifest, sensor, plan, root):
    result = []
    changed = {e['target'] for e in plan['entries']}
    for component, entries in [('driver', manifest['profiles'][sensor].get('files', [])), ('runtime', manifest['runtime']['files'])]:
        for entry in entries:
            if _matches(entry, root):
                result.append({k: v for k, v in dict(entry, component=component, status='installed' if entry['target'] in changed else 'retained').items() if k != 'source'})
    for entry in plan['entries']:
        if 'content' in entry:
            result.append({'target': entry['target'], 'sha256': hashlib.sha256(entry['content'].encode()).hexdigest(), 'component': entry['component'], 'status': 'installed'})
    return result


def apply_plan(bundle, manifest, plan, root=Path('/'), *, runner=common.run):
    root = Path(root)
    _require_root(root, runner)
    root = root.resolve()
    with _lock(root):
        fresh_manifest = manifests.load_manifest(bundle, verify=True)
        if _digest(fresh_manifest) != _digest(manifest):
            raise RuntimeError('Manifest changed; generate a new plan')
        snapshot = _inspect(manifest, plan['sensor'], plan['action'], root, runner)
        fresh = make_plan(bundle, manifest, plan['sensor'], plan['action'], snapshot, root)
        if fresh['blocked']:
            raise RuntimeError('Preflight is blocked: ' + ', '.join(x['code'] for x in fresh['findings'] if x['severity'] == 'BLOCK'))
        if fresh['fingerprint'] != plan.get('fingerprint') or _fingerprint(plan) != plan.get('fingerprint'):
            raise RuntimeError('Environment or plan changed; review a fresh plan')
        plan = fresh
        profile = manifest['profiles'][plan['sensor']]
        if plan['action'] in {'install', 'switch'}:
            _module_precheck(bundle, profile, root, runner)
        if any(x['component'] == 'runtime' for x in plan['entries']):
            with _staged_runtime(bundle, manifest) as stage:
                _runtime_check(manifest, snapshot, root, runner, stage)
        else:
            _runtime_check(manifest, snapshot, root, runner)
        _not_busy(runner)
        receipts = common.mapped(root, RECEIPTS)
        _secure_dir(receipts, root)
        operation = common.utc_now().replace(':', '').replace('+', '_') + '-' + uuid.uuid4().hex[:8]
        receipt = {'schema_version': 1, 'operation_id': operation, 'release_id': manifest['release_id'],
                   'sensor': plan['sensor'], 'action': plan['action'], 'kernel': plan['kernel'],
                   'runtime_stack_id': manifest['runtime']['stack_id'], 'timestamp': common.utc_now(),
                   'status': 'started', 'needs_reboot': plan['needs_reboot'],
                   'boot': {'overlay_name': profile.get('overlay_name'), 'needs_reboot': plan['needs_reboot']},
                   'loaded_verification': 'pending' if plan['needs_reboot'] else 'not_performed',
                   'manifest_sha256': plan['manifest_sha256'], 'backup_id': None, 'findings': fresh['findings'],
                   'changes': plan['changes']}
        receipt_path = receipts / (operation + '.json')
        common.atomic_json(receipt_path, receipt)
        backup = None
        if common.mapped(root, STATE).is_symlink():
            raise RuntimeError('Unexpected state symlink')
        previous_state = common.mapped(root, STATE).read_bytes() if common.mapped(root, STATE).is_file() else None
        if previous_state is not None:
            json.loads(previous_state)
        try:
            if plan['entries']:
                def backed_up(value):
                    nonlocal backup
                    backup = value
                    receipt.update(backup_id=Path(value).name, status='applying')
                    common.atomic_json(receipt_path, receipt)
                backup = transaction.apply_files(_transaction_entries(plan, root), common.mapped(root, BACKUPS),
                         {'operation_id': operation, 'kernel': plan['kernel'], 'action': plan['action'],
                          'architecture': snapshot['actual'].get('architecture'), 'plan': plan,
                          'previous_state': previous_state.decode() if previous_state is not None else None},
                         allowed_roots=_allowed(root), on_prepared=backed_up)
                receipt['backup_id'] = Path(backup).name
            _refresh(plan, root, runner)
            if not all(_matches(e, root) for e in plan['entries']):
                raise RuntimeError('Installed file checksum postcheck failed')
            if plan['action'] in {'install', 'switch'}:
                _module_postcheck(profile, root, runner)
            _runtime_check(manifest, snapshot, root, runner)
            receipt['files'] = _receipt_files(bundle, manifest, plan['sensor'], plan, root)
            receipt['status'] = 'deployed_pending_reboot' if plan['needs_reboot'] else 'runtime_updated' if plan['action'] == 'runtime' else 'verified_unchanged'
            common.atomic_json(receipt_path, receipt)
            common.atomic_json(common.mapped(root, STATE), receipt)
            return receipt
        except BaseException as exc:
            receipt['status'] = 'failed'
            receipt['error'] = str(exc)
            if backup is None and getattr(exc, 'backup_path', None):
                backup = exc.backup_path
                receipt['backup_id'] = Path(backup).name
            if backup:
                try:
                    transaction.restore_backup(backup, allowed_roots=_allowed(root))
                    _refresh(plan, root, runner)
                    receipt['rollback'] = 'files_restored_and_caches_refreshed'
                except BaseException as restore_error:
                    receipt['rollback'] = 'incomplete'
                    receipt['rollback_error'] = str(restore_error)
            common.atomic_json(receipt_path, receipt)
            raise RuntimeError('Deployment failed; receipt ' + operation + ': ' + str(exc)) from exc


def restore(backup_id, root=Path('/'), *, runner=common.run):
    if not isinstance(backup_id, str) or not re.fullmatch(r'[A-Za-z0-9_.+-]+', backup_id) or backup_id in {'.', '..'}:
        raise ValueError('Restore accepts a backup ID, not a path')
    root = Path(root)
    _require_root(root, runner)
    root = root.resolve()
    with _lock(root):
        backup = common.mapped(root, BACKUPS) / backup_id
        transaction._secure(backup, _fixture(root))
        record_path = backup / 'manifest.json'
        transaction._secure(record_path, _fixture(root))
        record = json.loads(record_path.read_text())
        metadata = record.get('metadata', {})
        plan = metadata.get('plan', {})
        if not isinstance(plan, dict) or plan.get('action') not in ACTIONS:
            raise ValueError('Backup does not belong to this installer')
        current_kernel = _run(runner, ['uname', '-r']).strip()
        current_arch = _run(runner, ['uname', '-m']).strip()
        if current_arch != metadata.get('architecture') or (plan['action'] != 'runtime' and current_kernel != metadata.get('kernel')):
            raise RuntimeError('Backup kernel or architecture differs from this environment')
        busy = _run(runner, ['ps', '-eo', 'comm='])
        if any(re.search(r'^(?:libcamera|rpicam)-(?:hello|still|vid|raw|jpeg)$', line.strip()) for line in busy.splitlines()):
            raise RuntimeError('Close camera applications before restore')
        # Never silently overwrite later/manual changes with an older backup.
        for entry in record.get('files', []):
            path = Path(entry['target'])
            roots, fixture = transaction._policy(_allowed(root))
            transaction._target(str(path), roots, fixture)
            current = _observe({'target': '/' + path.relative_to(root).as_posix() if _fixture(root) else str(path)}, root)
            new = {'kind': 'symlink', 'link': entry['new_symlink']} if entry.get('new_symlink') is not None else {'kind': 'file', 'sha256': entry['new_sha256']}
            old = entry['original']
            original = {'kind': old['kind']}
            if old['kind'] == 'file':
                original['sha256'] = old['sha256']
            elif old['kind'] == 'symlink':
                original['link'] = old['link']
            if current not in (new, original):
                raise RuntimeError('Target changed since the backup; review before restoring: ' + str(path))
        operation = 'restore-' + uuid.uuid4().hex
        receipt_path = common.mapped(root, RECEIPTS) / (operation + '.json')
        _secure_dir(receipt_path.parent, root)
        receipt = {'schema_version': 1, 'operation_id': operation, 'action': 'restore', 'backup_id': backup_id,
                   'timestamp': common.utc_now(), 'status': 'restoring', 'needs_reboot': plan.get('needs_reboot', False)}
        common.atomic_json(receipt_path, receipt)
        try:
            transaction.restore_backup(backup, allowed_roots=_allowed(root))
            _refresh(plan, root, runner)
            prior = metadata.get('previous_state')
            if prior is not None:
                common.atomic_json(common.mapped(root, STATE), json.loads(prior))
            else:
                common.atomic_json(common.mapped(root, STATE), {'schema_version': 1, 'status': 'restored_source_unknown', 'operation_id': operation, 'backup_id': backup_id, 'files': []})
            receipt['status'] = 'restored_pending_reboot' if receipt['needs_reboot'] else 'restored'
            common.atomic_json(receipt_path, receipt)
            return receipt
        except BaseException as exc:
            receipt.update(status='restore_incomplete', error=str(exc))
            common.atomic_json(receipt_path, receipt)
            raise RuntimeError('Restore incomplete; inspect receipt ' + operation + ': ' + str(exc)) from exc
