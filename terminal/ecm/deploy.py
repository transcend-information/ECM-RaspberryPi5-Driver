"""Explicit binary deployment, boot selection and reversible transactions.

No reboot, module load/unload, camera stream, package install or network access.
An alternate root is only a Python fixture facility; it must never be a CLI flag.
"""
from contextlib import contextmanager
import hashlib
from fnmatch import fnmatchcase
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

from . import common, manifest as manifests, transaction, update_state

STATE = '/var/lib/transcend-ecm/state.json'
RECEIPTS = '/var/lib/transcend-ecm/receipts'
BACKUPS = '/var/backups/ecm-terminal'
LOCK = update_state.LOCK
ACTIONS = {'install', 'switch', 'runtime'}


from .catalog import select_target, package_view, SelectedManifest, runtime_paths
from . import target_packages, install_target
from .camera_apps import reported_applications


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
    suffix = '' if profile['kernel'] == '6.12.25+rpt-rpi-2712' else '-' + profile['kernel']
    return {'target': '/etc/depmod.d/transcend-ecm-' + profile['module_name'] + suffix + '.conf',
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


def make_plan(bundle, manifest, sensor, action, snapshot, root=Path('/'), *, runner=common.run):
    """Return a complete read-only proposal, including blockers and preimages."""
    if action not in ACTIONS or sensor not in manifest['profiles']:
        raise ValueError('Unknown action or profile')
    root = Path(root).resolve()
    if not isinstance(manifest, SelectedManifest):
        manifest = select_target(manifest, snapshot.get('actual', {}).get('kernel'))
    profile = manifest['profiles'][sensor]
    runtime = manifest['runtime']
    findings = list(snapshot.get('findings', []))
    entries, changes, config_files = [], [], []
    selection = manifest.get('selection', {})
    explicit = selection.get('package_target')
    if explicit and explicit != sensor:
        raise ValueError('Selected package sensor differs')
    running = snapshot['actual'].get('kernel')
    cross = bool(explicit and running != profile.get('kernel') and action == 'install')
    pending = None
    if explicit:
        manifests.verify_choice(bundle, manifest, sensor)
    selected = None
    if explicit and action == 'install':
        selected = install_target.target(sensor, profile['kernel'])
        if selection['choice'] != selected['id']:
            selected = None
    if cross:
        findings = [dict(f, severity='WARN') if f['code'] in {'KERNEL', 'CAMERA_BUSY'} else f for f in findings]
    def warn(code, message):
        findings.append(common.issue('WARN', code, message, message, stages=[action]))

    def add_block(code, text, stages, aliases=()):
        # A preflight report may already contain this same blocking root cause.
        # Retain its richer evidence; a warning must never suppress a blocker.
        codes = {code, *aliases}
        if not any(f.get('code') in codes and f.get('severity') == 'BLOCK' and
                   (not f.get('stages') or action in f['stages']) for f in findings):
            findings.append(_issue(code, text, stages))

    if explicit and not running:
        add_block('RUNNING_KERNEL_UNKNOWN', 'Cannot establish the running kernel.', list(ACTIONS))
    if explicit and action != 'install' and running != profile.get('kernel'):
        add_block('CROSS_KERNEL_ACTION', 'Use Install to prepare a package for another kernel.', list(ACTIONS))
    if manifest.get('selection', {}).get('supported') is False:
        add_block('KERNEL_NO_BINARY', 'Kernel 沒有匹配成品／No matching kernel binary.', list(ACTIONS), aliases=('KERNEL',))
    if action in {'install', 'switch'} and not profile.get('available'):
        findings.append(_issue('PROFILE_UNAVAILABLE', '此相機尚未開放安裝／This profile is unavailable.', ['install', 'switch']))
    if action in {'install', 'switch'}:
        actual = snapshot.get('actual', {})
        if not cross and actual.get('kernel') != profile.get('kernel'):
            add_block('KERNEL_NO_BINARY', 'Kernel 沒有匹配成品／No matching kernel binary.', ['install', 'switch'], aliases=('KERNEL',))
        if actual.get('architecture') != profile.get('architecture'):
            add_block('ARCHITECTURE_MISMATCH', '架構不符／Architecture mismatch.', ['install', 'switch'], aliases=('ARCHITECTURE',))
        if not str(actual.get('model', '')).startswith(manifest['baseline']['model_prefix']):
            add_block('MODEL_UNSUPPORTED', '機型不符／Unsupported board model.', ['install', 'switch'], aliases=('BOARD_MODEL',))
    if action == 'runtime' and snapshot.get('actual', {}).get('architecture') != manifest['baseline']['architecture']:
        findings.append(_issue('RUNTIME_ARCHITECTURE_MISMATCH', '影像配套架構不符／Runtime architecture mismatch.', ['runtime']))
    driver = [_entry(bundle, x, 'driver') for x in profile.get('files', [])]
    tuning_only = bool(runtime.get('host_files') and runtime.get('files'))
    runtime_entries = [_entry(bundle, x, 'tuning' if tuning_only else 'runtime') for x in runtime.get('files', [])]
    host = snapshot.get('actual', {}).get('host_runtime', {})
    if (not cross and selection.get('runtime_sensor') == 'gc2093'
            and host.get('ready') and host.get('provider') != 'raspberry-pi-os'):
        runtime_entries = []  # The existing shared stack already supplies both camera components.
    runtime_ok = bool(runtime_entries) and all(_matches(x, root) for x in runtime_entries)
    if runtime.get('host_files'):
        runtime_ok = snapshot.get('actual', {}).get('host_runtime', {}).get('ready') is True
        repairable = tuning_only and action == 'runtime' and snapshot['actual']['host_runtime'].get('deployable')
        if not runtime_ok and not repairable and not (explicit and action == 'install'):
            add_block('HOST_RUNTIME_UNAVAILABLE', '系統影像配套不符／Installed system runtime failed validation.', list(ACTIONS))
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
    if explicit and action == 'install':
        detected = snapshot['sensor_state'].get('active_sensor')
        if detected != sensor:
            warn('DETECTED_TARGET_DIFF', 'Detected camera: ' + (detected or 'unidentified') + '; install target: ' + sensor)
        if cross:
            pending = 'Waiting for '+profile['kernel']+'. The boot service applies the selected package on that kernel.'
        else:
            qualified, reason = target_packages.runtime_assessment(bundle, manifest, snapshot, root, runner)
            if not qualified:
                pending = reason
            elif detected and detected != sensor and not runtime_ok and not tuning_only:
                pending = 'Keep the current camera runtime for this session. Recheck after switching hardware.'
        if pending:
            warn('TARGET_ACTIVATION_PENDING' if cross else 'TARGET_RUNTIME_PENDING', pending)
    candidates = []
    if cross:
        candidates.extend(target_packages.prepared_entries(driver + runtime_entries, selection))
    elif action == 'install':
        candidates.extend(driver + [_override(profile)] if profile.get('available') else [])
    if not cross and action in {'install', 'runtime'} and (not runtime_ok or tuning_only):
        candidates.extend(target_packages.prepared_entries(runtime_entries, selection)
                          if pending and not tuning_only else runtime_entries)
    if action == 'switch':
        if not driver or not all(_matches(x, root) for x in driver) or not _matches(_override(profile), root):
            findings.append(_issue('SWITCH_NEEDS_INSTALL', '目標成品或索引設定不完整，請先安裝／Install the complete target profile first.', ['switch']))
        if not runtime_ok:
            findings.append(_issue('SWITCH_NEEDS_RUNTIME', '影像配套不匹配，請先修復／Repair runtime before switching.', ['switch']))
    if selected:
        # The target runtime can point to a hello that does not exist on the
        # running image. Read the running system separately for the comparison.
        current = _inspect(select_target(manifest.catalog, running), 'auto', 'check', root, runner)
        values = install_target.environment_values(current['actual'], manifest, selected)
        for key, expected in values['target'].items():
            seen = values['actual'][key]
            matches = str(seen or '').lstrip('v').split('+')[0] == str(expected) if key == 'libcamera_version' else seen == expected
            if not matches:
                warn('SELECTED_' + key.upper(), f'{key}: actual {seen or "unknown"}, target {expected}')
        path = common.mapped(root, install_target.INTENT)
        _check_secure_dir(path.parent, root)
        candidates.append(install_target.intent_entry(bundle, root, selected, cross))
        modules = common.mapped(root, '/lib/modules/' + profile['kernel'])
        if cross and (modules / 'modules.dep').is_file():
            candidates += [dict(e, component='target-module') for e in driver if e['target'].endswith('.ko.xz')]
    for item in candidates:
        if item['component'] == 'prepared':
            try:
                _check_secure_dir(common.mapped(root, item['target']).parent, root)
            except (OSError, ValueError) as exc:
                add_block('UNSAFE_PREPARATION_DIRECTORY', str(exc), [action])
        item['before'] = _observe(item, root)
        if not _matches(item, root):
            entries.append(item)
            changes.append({'component': item['component'], 'target': item['target'], 'operation': 'replace' if item['before']['kind'] != 'absent' else 'create'})
    if not cross and action in {'install', 'switch'} and profile.get('available'):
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
    try:
        _check_secure_dir(common.mapped(root, LOCK).parent, root)
    except (OSError, ValueError) as exc:
        add_block('UNSAFE_TRANSACTION_DIRECTORY', str(exc), list(ACTIONS))
    if not cross and snapshot.get('busy') and action in {'install', 'runtime'}:
        findings.append(_issue('CAMERA_BUSY', '請先關閉相機程式／Close camera applications first.', ['install', 'runtime']))
    findings, summary = common.normalize_findings(findings)
    # Environment stages name actions; internal labels cover explicit dependencies.
    stages = {'runtime'} if action == 'runtime' else {action, 'driver', 'boot', 'runtime'}
    blocked = any(f.get('severity') == 'BLOCK' and (not f.get('stages') or bool(stages.intersection(f['stages']))) for f in findings)
    watched = candidates if cross else driver + runtime_entries + candidates
    before_files = {e['target']: _observe(e, root) for e in watched}
    before_files = [{'target': k, 'observed': v} for k, v in sorted(before_files.items())]
    plan = {'schema_version': 1, 'release_id': manifest['release_id'], 'sensor': sensor,
            'action': action, 'entries': entries, 'config_files': config_files,
            'findings': findings, 'summary': summary, 'changes': changes, 'blocked': blocked,
            'needs_reboot': (any(e['component'] in {'driver', 'boot', 'module-index'} for e in entries) or
                             (action != 'runtime' and (not _loaded_matches(profile, snapshot.get('module', {})) or
                              snapshot.get('boot', {}).get('live_frequency_hz') != [profile.get('link_frequency_hz')]))),
            'runtime_retained': runtime_ok, 'kernel': snapshot.get('actual', {}).get('kernel'),
            'selection': manifest.get('selection'), 'runtime_stack_id': runtime.get('stack_id'),
            'before_files': before_files, 'actual': snapshot.get('actual', {}),
            'manifest_sha256': common.sha256(Path(bundle) / 'manifest.json')}
    if selected:
        plan['comparison'] = values
    if explicit:
        plan.update(target_kernel=profile['kernel'], prepare_only=cross, runtime_pending=pending,
                    detected_sensor=snapshot['sensor_state'].get('active_sensor'))
        if cross:
            plan.update(needs_reboot=False, runtime_retained=False)
    plan['fingerprint'] = _fingerprint(plan)
    return plan


def _fingerprint(plan):
    data = {key: plan.get(key) for key in ('release_id', 'sensor', 'action', 'entries', 'before_files', 'manifest_sha256',
                                             'selection', 'runtime_stack_id', 'target_kernel', 'prepare_only', 'detected_sensor',
                                             'kernel', 'blocked', 'needs_reboot')}
    actual = plan.get('actual', {})
    data['host'] = {k: actual.get(k) for k in ('architecture', 'model', 'app', 'applications', 'runtime_override_names')}
    data['runtime_pending'] = bool(plan.get('runtime_pending'))
    return _digest(data)


def _inspect(manifest, sensor, action, root, runner):
    from .environment import inspect_environment
    return inspect_environment(manifest, sensor, action, root=root, runner=runner)


def _run(runner, args, include_stderr=False, **kwargs):
    result = runner([str(x) for x in args], **kwargs)
    if (result.get('returncode') != 0 or result.get('timed_out') or result.get('missing') or
            result.get('truncated') or result.get('cleanup_incomplete')):
        raise RuntimeError('Check failed: ' + ' '.join(str(x) for x in args) + ': ' + result.get('stderr', '')[-2000:])
    return result.get('stdout', '') + ('\n' + result.get('stderr', '') if include_stderr else '')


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


def _check_secure_dir(path, root):
    transaction._check_parents(path)
    if path.is_symlink():
        raise ValueError('Unsafe directory symlink: ' + str(path))
    if not _fixture(root):
        for ancestor in (path, *path.parents):
            if ancestor.exists():
                st = ancestor.stat()
                if not ancestor.is_dir() or st.st_uid != 0 or stat.S_IMODE(st.st_mode) & 0o022:
                    raise PermissionError('Unsafe directory ownership: ' + str(ancestor))


def _secure_dir(path, root):
    _check_secure_dir(path, root)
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
        prior = update_state.marker(root)
        update_state.write(root, **{**prior, 'lock':update_state.lock_identity(os.fstat(descriptor))})
        yield
    except BlockingIOError as exc:
        raise RuntimeError('Another ECM operation holds the lock') from exc
    finally:
        os.close(descriptor)


def _fdt_frequency(path, profile=None):
    data = Path(path).read_bytes()
    if len(data) < 40:
        raise ValueError('Truncated DTBO')
    header = struct.unpack('>10I', data[:40])
    magic, total, start, strings = header[:4]
    end = start + header[9]
    if magic != 0xd00dfeed or total > len(data) or end > total or strings + header[8] > total:
        raise ValueError('Invalid DTBO header')
    result, cursor = [], start
    nodes, compatible = [], []
    while cursor + 4 <= end:
        token = struct.unpack_from('>I', data, cursor)[0]
        cursor += 4
        if token == 1:
            stop = data.find(b'\0', cursor, end)
            if stop < 0:
                raise ValueError('Invalid DTBO node')
            nodes.append(data[cursor:stop])
            cursor = (stop + 4) & ~3
        elif token == 2:
            if not nodes:
                raise ValueError('Unbalanced DTBO path')
            nodes.pop()
        elif token == 3:
            if cursor + 8 > end:
                raise ValueError('Truncated DTBO property')
            length, nameoff = struct.unpack_from('>II', data, cursor)
            cursor += 8
            namepos = strings + nameoff
            namestop = data.find(b'\0', namepos, strings + header[8])
            if nameoff >= header[8] or namestop < 0 or cursor + length > end:
                raise ValueError('Invalid DTBO property bounds')
            if profile and nodes and data[namepos:namestop] == b'compatible' and b'__overlay__' in nodes:
                compatible.append((nodes[-1], data[cursor:cursor+length]))
            if data[namepos:namestop] == b'link-frequencies':
                if length == 0 or length % 8:
                    raise ValueError('Invalid link frequency size')
                result.extend(struct.unpack('>' + 'Q' * (length // 8), data[cursor:cursor + length]))
            cursor = (cursor + length + 3) & ~3
        elif token == 9:
            if profile and profile.get('of_compatible'):
                node = {'gc2093':b'gc2093@37','imx675':b'imx675@1a'}[profile['sensor']]
                if compatible != [(node, profile['of_compatible'].encode() + b'\0')]:
                    raise RuntimeError('Overlay sensor node or compatible differs from the target')
            return result
        elif token not in (2, 4):
            raise ValueError('Invalid DTBO token')
    raise ValueError('DTBO end token missing')


def _aliases(profile, root):
    sensor = profile['sensor']
    compatible = profile.get('of_compatible') or {'imx675':'sony,imx675','gc2093':'galaxycore,gc2093'}[sensor]
    aliases = {'of:N' + sensor + 'T(null)C' + compatible}
    for p in common.mapped(root, '/sys/bus/i2c/devices').glob('*/modalias'):
        value = common.read_text(p)
        if value.startswith('of:') and compatible in value.split('C')[1:]:
            aliases.add(value)
    return sorted(aliases)


def _claims(pattern, aliases):
    if not pattern.startswith(('of:', '*', '?', '[', 'o*', 'o?', 'o[', 'of*', 'of?', 'of[')):
        return False
    return any(fnmatchcase(alias, pattern) or fnmatchcase(alias.replace('-', '_'), pattern)
               for alias in aliases)


# Pi Bookworm indexes two universal OF aliases for a platform-only UIO
# device. Never exempt another module, kernel, option or alternate path.
UIO = 'uio_pdrv_genirq'
UIO_FILES = {
    'uio': 'f5b678501dfb874e6001294c2e8e02f9dc6f0030ea66dd083cb7079dc4f7dc60',
    UIO: '649aa09f9bb2080adc10aec6a047f943abaea90690ee27c612c34abaa6fa7664',
}


def _platform_uio(profile, root):
    if profile['kernel'] != '6.12.25+rpt-rpi-2712':
        return []
    if 'uio_pdrv_genirq.' in common.read_text(common.mapped(root,'/proc/cmdline')).replace('-','_'):
        return []
    directory = common.mapped(root, '/lib/modules/' + profile['kernel'] + '/kernel/drivers/uio')
    paths = []
    for name,digest in UIO_FILES.items():
        f = directory / (name + '.ko.xz')
        if f.is_symlink() or not f.is_file() or common.sha256(f) != digest:
            return []
        paths.append(f.resolve())
    return paths


def _alias_conflict(parts, name, aliases, uio):
    if len(parts)!=3 or parts[0]!='alias' or parts[2]==name:
        return False
    if uio and parts[2]==UIO and parts[1] in ('of:N*T*','of:N*T*C*'):
        return False
    return _claims(parts[1],aliases)


def sony_conflict(root,kernel):
    aliases = ['of:Nimx675T(null)Csony,imx675']
    text = common.read_text(common.mapped(root, '/lib/modules/' + kernel + '/modules.alias'))
    return any(_alias_conflict(line.split(),'imx675',aliases,False)
               for line in text.splitlines() if 'sony_starvis2' in line.replace('-','_'))


def _module_precheck(bundle, profile, root, runner, *, prepare_only=False):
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
    aliases = _aliases(profile, root)
    if profile.get('of_compatible'):
        of = 'of:N*T*C' + profile['of_compatible']
        tables = _run(runner, ['modinfo', '-F', 'alias', source]).splitlines()
        if set(tables) != {of, of + 'C*'} or not all(any(_claims(t, [a]) for t in tables) for a in aliases):
            raise RuntimeError('Candidate module OF aliases differ from the target compatible')
    if _fdt_frequency(Path(bundle) / dtbo['source'], profile) != [profile['link_frequency_hz']]:
        raise RuntimeError('DTBO frequency differs from validated profile')
    if prepare_only:
        return
    name = profile['module_name']
    modules = common.mapped(root, '/lib/modules/' + profile['kernel'])
    if any(line.rsplit('/', 1)[-1] == name + '.ko' for line in common.read_text(modules / 'modules.builtin').splitlines()):
        raise RuntimeError('Sensor driver is built into the kernel')
    uio = _platform_uio(profile,root)
    protected = {name, *UIO_FILES} if uio else {name}
    for line in common.read_text(modules / 'modules.alias').splitlines():
        parts = line.split()
        if _alias_conflict(parts, name, aliases, uio):
            raise RuntimeError('Another module claims the same sensor alias: ' + line)
    # modprobe -c includes every kernel alias and commonly exceeds the bounded
    # runner's retained output. Inspect the entire stream, retaining our sensor
    # lines only; a truncated/incomplete stream still fails closed.
    def relevant(line):
        fields = line.split()
        if len(fields) == 3 and fields[0] == 'alias':
            return _claims(fields[1], aliases)
        return len(fields) >= 2 and fields[1].replace('-', '_') in protected
    config = _run(runner, ['modprobe', '-c'], stdout_filter=relevant)
    for line in config.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] in {'install', 'blacklist', 'softdep', 'options'} and parts[1].replace('-', '_') in protected:
            raise RuntimeError('Existing modprobe rule requires review: ' + line)
        if _alias_conflict(parts, name, aliases, uio):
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


def _runtime_check(manifest, snapshot, root, runner, stage=None):
    if manifest.get('runtime', {}).get('host_files'):
        from .runtime_selection import check_host
        result = check_host(manifest['runtime'], root, runner)
        if not result['ready']:
            raise RuntimeError(result['reason'])
        return result
    selected = reported_applications(snapshot)
    if not all(selected.values()):
        raise RuntimeError('No complete camera application pair found; install rpicam-apps before deployment')
    app, still = (common.mapped(root, selected[role]) for role in ('hello', 'still'))
    env = _clean_env()
    paths = runtime_paths(manifest['runtime'])
    libdir = common.mapped(stage or root, paths['libdir'])
    if stage:
        env['LD_LIBRARY_PATH'] = str(libdir)
        env['LIBCAMERA_IPA_MODULE_PATH'] = str(common.mapped(stage, paths['ipa_dir']))
        env['LIBCAMERA_IPA_PROXY_PATH'] = str(common.mapped(stage, paths['proxy_dir']))
        env['LIBCAMERA_IPA_CONFIG_PATH'] = str(common.mapped(stage, paths['prefix'] + '/share/libcamera/ipa'))
    for entry in manifest['runtime']['files']:
        target = entry['target']
        elf_candidate = re.search(r'\.so(?:\.\d+)*$', target) or target.endswith('/raspberrypi_ipa_proxy')
        if 'source' in entry and elf_candidate:
            output = _run(runner, ['ldd', '-r', common.mapped(stage or root, target)], env=env, include_stderr=True)
            if 'not found' in output or 'undefined symbol:' in output:
                raise RuntimeError('Runtime dependencies or ABI invalid: ' + target)
    soname = manifest['runtime'].get('app_soname', 'libcamera.so.0.5')
    checked = []
    for executable in (app, still):
        output = _run(runner, ['ldd', '-r', executable], env=env, include_stderr=True)
        for name in (soname, soname.replace('libcamera.so', 'libcamera-base.so', 1)):
            expected = next((entry for entry in manifest['runtime']['files']
                             if entry['target'] == paths['libdir'] + '/' + name), None)
            match = re.search(r'^\s*' + re.escape(name) + r'\s+=>\s+(\S+)', output, re.M)
            if expected is None or not match:
                raise RuntimeError('Camera app does not resolve the selected runtime library: ' + str(executable) + ': ' + name)
            actual_path = Path(match.group(1))
            expected_path = common.mapped(stage or root, expected['target'])
            if (actual_path.resolve() != expected_path.resolve() or not actual_path.is_file() or
                    common.sha256(actual_path) != expected['sha256']):
                raise RuntimeError('Camera app runtime library identity differs: ' + name + ' (' + str(executable) + ')')
        if 'not found' in output or 'undefined symbol:' in output:
            raise RuntimeError('Camera app dependencies or ABI invalid: ' + str(executable))
        _run(runner, [executable, '--version'], env=env)
        checked.append(str(executable))
    return {'applications': checked, 'soname': soname, 'dependencies_and_resolution': 'passed',
            'capture': 'not_performed'}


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
    if 'target-module' in components:
        _run(runner, ['depmod', '-a', plan['target_kernel']], timeout=60)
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
    uio = _platform_uio(profile,root)
    for alias in _aliases(profile, root):
        if profile.get('of_compatible'):
            names = _run(runner, ['modprobe', '--resolve-alias', '--set-version', profile['kernel'], alias]).split()
            if set(names) - ({UIO} if uio else set()) != {profile['module_name']}:
                raise RuntimeError('The target modalias must resolve only to ' + profile['module_name'] + ': ' + alias)
        result = _run(runner, ['modprobe', '--show-depends', '--set-version', profile['kernel'], alias])
        paths = [Path(line.split()[1]).resolve() for line in result.splitlines()
                 if line.startswith('insmod ') and len(line.split()) >= 2]
        if uio:
            for line in result.splitlines():
                words = line.split()
                if words and (words[0]=='install' or (len(words)>2 and Path(words[1]).resolve() in uio)):
                    raise RuntimeError('Unexpected module command or UIO parameter')
            paths = [p for p in paths if p not in uio]
        if paths != selected or expected.resolve() not in paths:
            raise RuntimeError('Device modalias does not select the approved module: ' + alias)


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
    verified = plan['actual'].get('host_runtime', {}).get('verified_files', manifest['runtime'].get('host_files', {}))
    for target, digest in verified.items():
        if plan.get('runtime_pending') or any(item['target'] == target for item in result):
            continue
        result.append({'target': target, 'sha256': digest, 'component': 'host-runtime', 'status': 'retained'})
    for entry in plan['entries']:
        if 'content' in entry and entry['component'] != 'selection':
            result.append({'target': entry['target'], 'sha256': hashlib.sha256(entry['content'].encode()).hexdigest(), 'component': entry['component'], 'status': 'installed'})
    return result


def _restore_private_state(root, metadata, operation, backup_id):
    if metadata['plan'].get('prepare_only'):
        return
    state = common.mapped(root, STATE)
    if 'previous_state' not in metadata:
        common.atomic_json(state, {'schema_version': 1, 'status': 'restored_source_unknown',
                                   'operation_id': operation, 'backup_id': backup_id, 'files': []})
        return
    previous = metadata['previous_state']
    if previous is None:
        state.unlink(missing_ok=True)
        transaction._sync_directory(state.parent)
        return
    if not isinstance(previous, str) or not isinstance(json.loads(previous), dict):
        raise ValueError('Invalid previous Manager state in backup')
    transaction._atomic(state, previous.encode('utf-8'), metadata={
        'mode': 0o600, 'uid': os.geteuid(), 'gid': os.getegid()})


def apply_plan(bundle, manifest, plan, root=Path('/'), *, runner=common.run):
    root = Path(root)
    _require_root(root, runner)
    root = root.resolve()
    with _lock(root):
        return _apply_locked(bundle, manifest, plan, root, runner=runner)


def _apply_locked(bundle, manifest, plan, root, *, runner, boot_apply=False):
    if not isinstance(manifest, SelectedManifest):
        manifest = select_target(manifest, plan.get('kernel'))
    catalog = manifests.load_manifest(bundle, verify=not bool(manifest.get('manager')))
    selection = plan.get('selection') or {}
    if selection.get('package_target'):
        fresh_manifest = package_view(catalog, selection['target_kernel'], selection['choice'], plan['sensor'])
    else:
        fresh_manifest = select_target(catalog, plan.get('kernel'), selection.get('choice'),
                                       sensor=selection.get('runtime_sensor'))
    if catalog.get('manager'):
        manifests.verify_choice(bundle, fresh_manifest, plan['sensor'])
    if _digest(fresh_manifest) != _digest(manifest):
        raise RuntimeError('Manifest changed; generate a new plan')
    snapshot = _inspect(manifest, plan['sensor'], plan['action'], root, runner)
    fresh = make_plan(bundle, manifest, plan['sensor'], plan['action'], snapshot, root, runner=runner)
    if fresh['blocked']:
        raise RuntimeError('Preflight is blocked: ' + ', '.join(x['code'] for x in fresh['findings'] if x['severity'] == 'BLOCK'))
    if fresh['fingerprint'] != plan.get('fingerprint') or _fingerprint(plan) != plan.get('fingerprint'):
        raise RuntimeError('Environment or plan changed; review a fresh plan')
    plan = fresh
    prior = update_state.marker(root)
    pending = prior.get('status') == 'incomplete'
    choice = (plan.get('selection') or {}).get('choice')
    if pending and (prior.get('action'),prior.get('kernel'),prior.get('choice'),prior.get('manifest'),prior.get('sensor')) != (
            plan['action'],plan['kernel'],choice,plan['manifest_sha256'],plan['sensor']):
        raise RuntimeError('Review the originally selected update or restore its backup first.')
    if pending and (prior.get('edition') != 'general' or
                    prior.get('target_kernel', prior.get('kernel')) != selection.get('target_kernel', plan['kernel'])):
        raise RuntimeError('Target package differs from interrupted update.')
    resume_backup = prior.get('backup') if pending else None
    progress = dict(lock=prior['lock'], edition='general', sensor=plan['sensor'], action=plan['action'], kernel=plan['kernel'], choice=choice,
                    target_kernel=selection.get('target_kernel', plan['kernel']),
                    manifest=plan['manifest_sha256'], status='incomplete', backup=resume_backup)
    profile = manifest['profiles'][plan['sensor']]
    if plan['action'] in {'install', 'switch'}:
        _module_precheck(bundle, profile, root, runner, prepare_only=bool(plan.get('prepare_only')))
    if plan.get('runtime_pending'):
        pass  # Preparation never activates unverified libraries.
    elif any(x['component'] == 'tuning' for x in plan['entries']):
        host = snapshot['actual']['host_runtime']
        if not (host['ready'] or host.get('deployable')):
            raise RuntimeError(host['reason'])
    elif any(x['component'] == 'runtime' for x in plan['entries']):
        with _staged_runtime(bundle, manifest) as stage:
            _runtime_check(manifest, snapshot, root, runner, stage)
    else:
        _runtime_check(manifest, snapshot, root, runner)
    if not plan.get('prepare_only'):
        _not_busy(runner)
    receipts = common.mapped(root, RECEIPTS)
    _secure_dir(receipts, root)
    operation = common.utc_now().replace(':', '').replace('+', '_') + '-' + uuid.uuid4().hex[:8]
    receipt = {'schema_version': 1, 'operation_id': operation, 'release_id': manifest['release_id'],
               'sensor': plan['sensor'], 'action': plan['action'], 'kernel': plan['kernel'],
               'runtime_stack_id': manifest['runtime']['stack_id'], 'selection': manifest.get('selection'), 'timestamp': common.utc_now(),
               'status': 'started', 'needs_reboot': plan['needs_reboot'], 'comparison': plan.get('comparison'),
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
        if not isinstance(json.loads(previous_state), dict):
            raise ValueError('Invalid previous Manager state; inspect the installation record')
    try:
        state_written = False
        update_state.write(root, **progress)
        original_plan = plan
        original_dir = None
        if resume_backup:
            if not re.fullmatch(r'[A-Za-z0-9_+-]+',resume_backup):
                raise ValueError('Invalid recovery backup ID')
            original_dir = common.mapped(root, BACKUPS) / resume_backup
            original_record = transaction.restore_backup(original_dir, allowed_roots=_allowed(root), validate_only=True)
            original_plan = original_record['metadata']['plan']
        if plan['entries'] or resume_backup:
            def backed_up(value):
                nonlocal backup
                backup = value
                progress['backup'] = Path(value).name
                update_state.write(root, **progress)
                receipt.update(backup_id=Path(value).name, status='applying')
                common.atomic_json(receipt_path, receipt)
            backup = transaction.apply_files(_transaction_entries(plan, root), common.mapped(root, BACKUPS),
                     {'operation_id': operation, 'kernel': plan['kernel'], 'action': plan['action'],
                      'architecture': snapshot['actual'].get('architecture'), 'plan': plan,
                      'previous_state': previous_state.decode() if previous_state is not None else None},
                     allowed_roots=_allowed(root), on_prepared=backed_up, resume_from=original_dir)
            receipt['backup_id'] = Path(backup).name
        _refresh(original_plan, root, runner)
        for entry in plan['entries']:
            if not _matches(entry, root):
                raise RuntimeError('Installed file checksum postcheck failed: ' + entry['target'])
        if not plan.get('prepare_only') and plan['action'] in {'install', 'switch'}:
            _module_postcheck(profile, root, runner)
        receipt['runtime_validation'] = ({'ready': False, 'reason': plan['runtime_pending']}
                                         if plan.get('runtime_pending') else _runtime_check(manifest, snapshot, root, runner))
        receipt.update(target_kernel=selection.get('target_kernel', plan['kernel']), current_sensor=plan.get('detected_sensor'),
                       prepare_only=bool(plan.get('prepare_only')))
        receipt['files'] = _receipt_files(bundle, manifest, plan['sensor'], plan, root)
        receipt['status'] = 'deployed_pending_reboot' if plan['needs_reboot'] else 'runtime_updated' if plan['action'] == 'runtime' else 'verified_unchanged'
        if receipt['status'] == 'verified_unchanged' and any(e['component'] == 'tuning' for e in plan['entries']):
            receipt['status'] = 'runtime_updated'
        if plan.get('prepare_only'):
            receipt.update(status='files_prepared', files=[{'target': e['target'], 'component': e['component']} for e in plan['entries']],
                           boot={'changed': False}, loaded_verification='not_activated')
        receipt['resumed_original_backup'] = bool(resume_backup)
        if resume_backup:
            receipt['original_changes'] = original_plan['changes']
        common.atomic_json(receipt_path, receipt)
        if not plan.get('prepare_only'):
            common.atomic_json(common.mapped(root, STATE), receipt)
            state_written = True
        if not boot_apply and plan['action'] == 'install' and selection.get('package_target'):
            intent = install_target.read(root, install_target.INTENT)
            if (intent and intent['target']['id'] == choice and intent['target']['sensor'] == plan['sensor']
                    and intent['target']['kernel'] == plan.get('target_kernel')):
                details = dict(backup_id=receipt['backup_id'], operation_id=operation)
                if plan.get('prepare_only'):
                    status = 'waiting_for_kernel'
                elif plan['needs_reboot']:
                    status = 'restart_target_kernel'
                else:
                    from .cli import verification_report
                    checked = _inspect(manifest, plan['sensor'], 'verify', root, runner)
                    verification = verification_report(manifest, plan['sensor'], checked)['verification']
                    details['verification'] = verification
                    status = 'active' if verification['passed'] else 'verification_failed'
                install_target.publish(root, intent, status, **details)
        update_state.write(root, lock=prior['lock'],status='complete')
        return receipt
    except BaseException as exc:
        receipt['status'] = 'failed'
        receipt['error'] = str(exc)
        if backup is None and getattr(exc, 'backup_path', None):
            backup = exc.backup_path
            receipt['backup_id'] = Path(backup).name
        if backup:
            try:
                original = transaction.restore_backup(backup, allowed_roots=_allowed(root))
                _refresh(original_plan, root, runner)
                _restore_private_state(root, original['metadata'], operation, receipt['backup_id'])
                update_state.write(root, lock=prior['lock'],status='restored')
                receipt['rollback'] = 'files_restored_and_caches_refreshed'
            except BaseException as restore_error:
                receipt['rollback'] = 'incomplete'
                receipt['rollback_error'] = str(restore_error)
        elif state_written:
            _restore_private_state(root, {'plan': plan, 'previous_state': previous_state.decode() if previous_state is not None else None}, operation, None)
            update_state.write(root, lock=prior['lock'], status='restored')
        common.atomic_json(receipt_path, receipt)
        raise RuntimeError('Deployment failed; receipt ' + operation + ': ' + str(exc)) from exc


def restore(backup_id, root=Path('/'), *, runner=common.run):
    if not isinstance(backup_id, str) or not re.fullmatch(r'[A-Za-z0-9_.+-]+', backup_id) or backup_id in {'.', '..'}:
        raise ValueError('Restore accepts a backup ID, not a path')
    root = Path(root)
    _require_root(root, runner)
    root = root.resolve()
    with _lock(root):
        prior = update_state.marker(root)
        if prior.get('status') == 'incomplete' and prior.get('backup') not in (None,backup_id):
            raise ValueError('Restore the original backup of the interrupted update first.')
        backup = common.mapped(root, BACKUPS) / backup_id
        transaction._secure(backup, _fixture(root))
        record_path = backup / 'manifest.json'
        transaction._secure(record_path, _fixture(root))
        record = json.loads(record_path.read_text())
        metadata = record.get('metadata', {})
        plan = metadata.get('plan', {})
        if not isinstance(plan, dict) or plan.get('sensor') not in ('gc2093','imx675') or plan.get('action') not in ACTIONS:
            raise ValueError('Backup does not belong to this installer')
        current_kernel = _run(runner, ['uname', '-r']).strip()
        current_arch = _run(runner, ['uname', '-m']).strip()
        passive = plan.get('prepare_only') is True
        if passive:
            selection = plan.get('selection') or {}
            prefix = '/var/lib/transcend-ecm-prepared/{target_kernel}/{package_target}/{choice}/'.format(**selection)
            allowed = {common.mapped(root, install_target.INTENT),
                       common.mapped(root, '/lib/modules/' + selection['target_kernel'] +
                                     '/updates/transcend/' + plan['sensor'] + '.ko.xz')}
            if (not record.get('files') or any(Path(f['target']) not in allowed and
                    not Path(f['target']).is_relative_to(common.mapped(root, prefix)) for f in record['files']) or
                    any(e['component'] not in ('selection','target-module','prepared') for e in plan['entries'])):
                raise ValueError('Invalid passive package backup')
        if current_arch != metadata.get('architecture') or (not passive and plan['action'] != 'runtime' and current_kernel != metadata.get('kernel')):
            raise RuntimeError('Backup kernel or architecture differs from this environment')
        busy = '' if passive else _run(runner, ['ps', '-eo', 'comm='])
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
        update_state.write(root, lock=prior['lock'],status='incomplete',edition='general',sensor=plan['sensor'],action='restore',backup=backup_id)
        try:
            transaction.restore_backup(backup, allowed_roots=_allowed(root))
            _refresh(plan, root, runner)
            _restore_private_state(root, metadata, operation, backup_id)
            if any(e['target'] == install_target.INTENT for e in plan['entries']):
                previous = install_target.read(root, install_target.INTENT)
                if previous.get('phase') == 'waiting_for_kernel':
                    install_target.publish(root, previous, 'restored', backup_id=backup_id)
            receipt['status'] = 'restored_pending_reboot' if receipt['needs_reboot'] else 'restored'
            common.atomic_json(receipt_path, receipt)
            update_state.write(root, lock=prior['lock'],status='restored')
            return receipt
        except BaseException as exc:
            receipt.update(status='restore_incomplete', error=str(exc))
            common.atomic_json(receipt_path, receipt)
            raise RuntimeError('Restore incomplete; inspect receipt ' + operation + ': ' + str(exc)) from exc
