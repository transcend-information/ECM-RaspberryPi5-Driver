"""Catalog-backed install choices and passive, versioned package preparation."""
from pathlib import Path

from . import common, hello_runtime, ecm300_preview
from .catalog import package_view, runtime_paths


def choices(catalog, sensor, running, assessments):
    assessed = {row['id']: row for row in assessments}
    rows = []
    for option in catalog['manager']['runtimes']:
        if sensor not in option['sensors']:
            continue
        for kernel in option['kernels']:
            view = package_view(catalog, kernel, option['id'], sensor)
            driver = view['profiles'][sensor]
            if not driver['available']:
                continue
            row = assessed.get(option['id'], {}) if kernel == running else {}
            runtime = view['runtime']
            version = option['runtime_version'] if option.get('host') else runtime_paths(runtime)['version']
            automatic = option.get('auto_install', True)
            if option['id'] == hello_runtime.CHOICE:
                automatic = (automatic and sensor == 'imx675' and running == kernel == hello_runtime.KERNEL
                             and driver['module_srcversion'] == hello_runtime.SRCVERSION
                             and driver['module_version'] == hello_runtime.VERSION
                             and row.get('installed') is True and row.get('ready') is True
                             and row.get('private_preview') is True)
            if option['id'] == ecm300_preview.CHOICE:
                automatic = (option.get('auto_install') is True and sensor == 'imx675'
                             and running == kernel == ecm300_preview.KERNEL
                             and driver['module_srcversion'] == ecm300_preview.SRCVERSION
                             and driver['module_version'] == ecm300_preview.VERSION
                             and driver.get('of_compatible') == ecm300_preview.COMPATIBLE
                             and option.get('host') == next(r['host'] for r in catalog['manager']['runtimes'] if r['id']=='system-08')
                             and row.get('installed') is True and row.get('ready') is True)
            rows.append(dict(id=option['id'], kernel=kernel, sensor=sensor, version=version,
                             kind=option.get('runtime_type','Compatibility'),
                             identity=driver['module_version'] or 'srcversion ' + driver['module_srcversion'],
                             srcversion=driver['module_srcversion'], overlay=driver['overlay_name'] + '.dtbo',
                             auto_install=automatic and not row.get('alias_conflict'), terminal_hello=bool(option.get('terminal_hello')),
                             coverage=option['coverage'][sensor], preferred=sensor in option.get('preferred_sensors', []),
                             ready=bool(row.get('ready')),
                             reason=row.get('alias_conflict') or row.get('reason')))
    return sorted(rows, key=lambda r: (r['kernel'] != running, not r['preferred']))


def recommendation(rows, running):
    eligible = [r for r in rows if r['kernel'] == running and r['ready'] and r.get('auto_install', True)]
    # Keep the manual list order while preferring the verified, installed Bookworm stack.
    return next((r for r in eligible if r['id'] in (hello_runtime.CHOICE, ecm300_preview.CHOICE)), eligible[0] if eligible else None)


def runtime_assessment(bundle, manifest, snapshot, root, runner):
    from .deploy import _runtime_check, _staged_runtime
    actual = snapshot['actual']
    if actual.get('runtime_override_names'):
        return False, 'Camera runtime environment overrides are active.'
    if manifest['runtime'].get('host_files'):
        host = actual.get('host_runtime') or {}
        return bool(host.get('ready') or host.get('deployable')), host.get('reason', 'System runtime not verified.')
    try:
        if actual.get('runtime_payload_matches'):
            _runtime_check(manifest, snapshot, root, runner)
        else:
            with _staged_runtime(bundle, manifest) as stage:
                _runtime_check(manifest, snapshot, root, runner, stage)
    except (OSError, ValueError, RuntimeError) as exc:
        return False, str(exc)
    return True, 'Compatibility runtime and matching camera applications verified.'


def prepared_entries(entries, selection):
    prefix = '/var/lib/transcend-ecm-prepared/{target_kernel}/{package_target}/{choice}'.format(**selection)
    return [dict(entry, component='prepared', target=prefix + entry['target']) for entry in entries]
