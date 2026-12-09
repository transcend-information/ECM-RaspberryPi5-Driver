"""Published Install environments and the boot-time handoff for a selected target."""
import hashlib
import json
import os
from pathlib import Path
import platform
import uuid

from . import common
from .catalog import package_view

ENVIRONMENTS = (
    ('6.12.25+rpt-rpi-2712', '0.5.2', {'gc2093': 'compat-0.5.2', 'imx675': 'imx675-sensorinfo1-k612-0.5.2'}),
    ('6.18.60+rpt-rpi-2712', '0.8.0', {'gc2093': 'system-08', 'imx675': 'imx675-ecm3001-system-08'}),
)
DIRECTORY = '/var/lib/transcend-ecm-prepared'
INTENT = DIRECTORY + '/selected.json'
RESULT = DIRECTORY + '/activation.json'


def target(sensor, kernel):
    for abi, version, choices in ENVIRONMENTS:
        if abi == kernel and sensor in choices:
            return dict(sensor=sensor, kernel=abi, version=version, id=choices[sensor])
    raise ValueError('Unknown camera or target kernel')


def read(root, logical):
    path = common.mapped(root, logical)
    if not path.is_symlink() and not path.exists():
        return {}
    if root == Path('/'):
        from .deploy import _check_secure_dir
        _check_secure_dir(path.parent, root)
        info = path.lstat()
        if info.st_uid or info.st_mode & 0o022:
            raise ValueError('Activation record must be root-owned and protected: ' + logical)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 65536:
        raise ValueError('Invalid activation record: ' + logical)
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError('Invalid activation record: ' + logical)
    return value


def boot_id(root):
    return common.read_text(common.mapped(root, '/proc/sys/kernel/random/boot_id')).strip()


def intent_entry(bundle, root, selected, cross):
    prev = read(root, INTENT)
    last = read(root, RESULT)
    phase = 'waiting_for_kernel' if cross else 'verify'
    data = dict(target=selected, manifest=common.sha256(Path(bundle) / 'manifest.json'), phase=phase)
    restored = prev.get('request') and last.get('request') == prev['request'] and last.get('status') == 'restored'
    if not restored and prev.get('target') == selected and prev.get('manifest') == data['manifest']:
        request = prev['request']
    else:
        seed = [prev, data, boot_id(root), last.get('report_id')]
        request = hashlib.sha256(json.dumps(seed, sort_keys=True).encode()).hexdigest()
    return dict(target=INTENT, component='selection', mode=0o644,
                content=json.dumps(dict(data, request=request), sort_keys=True) + '\n')


def environment_values(actual, view, selected):
    return {'actual': {key: actual.get(key) for key in ('os_id','os_version','kernel','libcamera_version')},
            'target': dict(os_id=view['baseline']['os_id'], os_version=view['baseline']['os_version'],
                           kernel=selected['kernel'], libcamera_version=selected['version'])}


def publish(root, intent, status, **details):
    from . import deploy
    item = dict(report_id=uuid.uuid4().hex, boot_id=boot_id(root), request=intent['request'],
                target=intent['target'], status=status, timestamp=common.utc_now(), **details)
    reports = common.mapped(root, deploy.RECEIPTS)
    deploy._secure_dir(reports, root)
    common.atomic_json(reports / ('activation-' + item['report_id'] + '.json'), item)
    common.atomic_json(common.mapped(root, RESULT), item, mode=0o644)
    return item


def summary(root=Path('/'), kernel=None):
    intent = read(root, INTENT)
    if not intent:
        return None
    selected = intent['target']
    last = read(root, RESULT)
    same = last.get('request') == intent['request']
    if same and last.get('status') == 'restored':
        status = 'restored'
    elif selected['kernel'] != (kernel or platform.release()):
        status = 'waiting_for_kernel'
    elif same and last.get('boot_id') == boot_id(root):
        status = last['status']
    else:
        status = 'verification_pending'
    return dict(target=selected, status=status, report_id=last.get('report_id') if same else None)


def activate(bundle, catalog, root=Path('/'), runner=common.run, verify=None):
    from . import cli, deploy, update_state
    root = Path(root)
    deploy._require_root(root, runner)
    with deploy._lock(root):
        intent = read(root, INTENT)
        if not intent:
            return {'status': 'no_selection'}
        selected = intent['target']
        try:
            if target(selected['sensor'], selected['kernel']) != selected:
                raise ValueError('Unknown selection in boot record')
            last = read(root, RESULT)
            if last.get('request') == intent['request'] and last.get('status') == 'restored':
                return last
            if intent['manifest'] != common.sha256(Path(bundle) / 'manifest.json'):
                raise ValueError('Package changed since the environment was selected')
            running = deploy._run(runner, ['uname', '-r']).strip()
            if running != selected['kernel']:
                return publish(root, intent, 'waiting_for_kernel', running_kernel=running)
            if update_state.marker(root).get('status') == 'incomplete':
                raise ValueError('An interrupted operation needs recovery in the Manager')
            if (last.get('request') == intent['request'] and last.get('status') == 'restart_target_kernel'
                    and last.get('boot_id') == boot_id(root) and intent['phase'] == 'verify'):
                return last
            view = package_view(catalog, running, selected['id'], selected['sensor'])
            receipt = {}
            if intent['phase'] == 'waiting_for_kernel':
                snapshot = deploy._inspect(view, selected['sensor'], 'install', root, runner)
                plan = deploy.make_plan(bundle, view, selected['sensor'], 'install', snapshot, root, runner=runner)
                receipt = deploy._apply_locked(bundle, view, plan, root, runner=runner, boot_apply=True)
            elif intent['phase'] != 'verify':
                raise ValueError('Unknown activation phase')
            # Firmware has already consumed the overlay for this boot. A fresh
            # overlay or module needs a further target-kernel boot before verification.
            checked = (verify or cli.verify)(view, selected['sensor'])['verification']
            if receipt.get('needs_reboot'):
                status = 'restart_target_kernel'
            else:
                status = 'active' if checked['passed'] else 'verification_failed'
            return publish(root, intent, status, verification=checked, backup_id=receipt.get('backup_id'),
                           operation_id=receipt.get('operation_id'), runtime=receipt.get('runtime_validation'))
        except (KeyError, OSError, ValueError, RuntimeError) as exc:
            return publish(root, intent, 'activation_failed', error=str(exc))


def main():
    from .manifest import load_manifest
    bundle = Path(__file__).resolve().parents[1]
    result = activate(bundle, load_manifest(bundle))
    print(json.dumps(result, ensure_ascii=True))
    return int(result['status'] in ('activation_failed', 'verification_failed'))


if __name__ == '__main__':
    raise SystemExit(main())
