"""Interactive manager. The rc5 deployment transaction owns every system write."""
import argparse
import json
import os
import platform
import subprocess
import sys
import uuid
from pathlib import Path

from . import __version__, cli, common, deploy, mode_preview, sensor_info, terminal_preview, preflight, update_state
from .catalog import select_target, package_view
from . import install_target, diagnostics, ecm300_preview, hello_runtime, target_packages
from .runtime_selection import candidates, choose


def label(sensor):
    return {'gc2093': 'ECM100 / GC2093', 'imx675': 'ECM300 (5 MP) / IMX675'}.get(sensor, 'Not identified')


def ask(text='Select: '):
    return input(text).strip().lower()


RULE = '-' * 47


def menu_divider():
    print(RULE)
    print()


def page(breadcrumb):
    if sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get('TERM') != 'dumb':
        print('\x1b[2J\x1b[H', end='')
    print(RULE)
    print(breadcrumb)
    print(RULE)


def show(value):
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def log(action, sensor, *, quiet=False, **fields):
    item = {'edition': 'general', 'action': action, 'sensor': sensor, 'operation_id': uuid.uuid4().hex, 'timestamp': common.utc_now(), **fields}
    path = cli.save_log(item)
    if not path:
        item['save_failed'] = True
    if not quiet or not path:
        if path:
            print(report_note(item), '|', path)
        else:
            print('Could not save report.')
    return item


def report_note(item):
    return 'Operation log not saved.' if item.get('save_failed') else 'Report ID: ' + item['operation_id']


def operation_result(action, sensor, result, message, **fields):
    item = log(action, sensor, result=result, quiet=True, **fields)
    return message + ' ' + report_note(item)


def options(bundle, catalog, sensor, installed_only=False):
    return candidates(bundle, catalog, platform.release(), sensor, cli.scan, installed_only=installed_only)


def report_dir():
    return Path('/var/lib/transcend-ecm/logs') if os.geteuid() == 0 else Path.home() / '.local/state/transcend-ecm/logs'


def reports():
    entries=[]
    for path in sorted(report_dir().glob('ecm-operation-*/operation.json'), reverse=True):
        try:
            data=json.loads(path.read_text())
            if isinstance(data,dict): entries.append(data)
        except (ValueError,OSError): continue
    if not entries:
        print('No reports yet')
        return
    limit = diagnostics.MAX_OPERATIONS + diagnostics.MAX_FAILURES
    for index,data in enumerate(entries[:limit],1):
        print(f"[{index}] {data.get('timestamp')}  {data.get('action')}  {data.get('operation_id')}  {data.get('result','')}")
    key=ask('View report [number, Report ID or B]: ')
    selected=next((r for r in entries if r.get('operation_id')==key),None)
    if key.isdecimal() and len(key)<=2 and 1<=int(key)<=min(limit,len(entries)):
        selected=entries[int(key)-1]
    if selected: show(selected)


def terminal_install_note(enabled):
    if not enabled:
        return ''
    try:
        return ' ' + terminal_preview.enable_for_user(Path.home())
    except OSError as exc:
        item=log('terminal-integration',None,result='warning',error=str(exc),quiet=True)
        return ' Bash integration deferred. Retry Install / Switch Camera when available. ' + report_note(item)


def model_name(sensor):
    return {'gc2093': 'ECM100 (GC2093)', 'imx675': 'ECM300 (IMX675)'}.get(sensor, 'Not identified')


def run_reviewed(bundle, sensor, selected, plan):
    command = 'update-runtime' if plan['action'] == 'runtime' else plan['action']
    argv = [sys.executable, '-B', str(bundle / 'launcher.py'), command, '--sensor', sensor,
            '--target-kernel', selected['kernel'], '--runtime-choice', selected['id'],
            '--reviewed-plan', plan['fingerprint'], '--yes', '--json']
    if os.geteuid() != 0:
        argv = ['sudo', '--', *argv]
    try:
        child = subprocess.run(argv, capture_output=True, text=True, check=False)
    except KeyboardInterrupt:
        return False, {'cancelled': True, 'error': 'Authorization or installation interrupted. Recheck the transaction before retrying.'}
    try:
        receipt = json.loads(child.stdout if child.stdout.strip() else child.stderr)
    except ValueError:
        receipt = {'error': 'Authorization or installer failed', 'detail': (child.stderr or child.stdout)[-1200:]}
    if not isinstance(receipt, dict):
        return False, {'error': 'Installer returned an invalid receipt.'}
    return child.returncode == 0, receipt


def install(bundle, catalog, recovery=None):
    snapshot = cli.scan(catalog, 'auto')
    actual = snapshot['actual']
    while True:
        if recovery:
            sensor = recovery['sensor']
        else:
            page('Home > Install / Switch Camera > Select camera model')
            print('Detected camera:', model_name(snapshot['sensor_state'].get('active_sensor')))
            print(RULE)
            print('[1] ECM100 (GC2093)')
            print('[2] ECM300 (IMX675)')
            print('[B] Back')
            key = ask('Select camera model: ')
            if key == 'b':
                return None
            sensor = {'1': 'gc2093', '2': 'imx675'}.get(key)
            if not sensor:
                continue
        while True:
            page('Home > Install / Switch Camera > ' + model_name(sensor) + ' > Select environment')
            print('Running kernel    :', actual.get('kernel') or 'Unknown')
            print('Active libcamera  :', actual.get('libcamera_version') or 'Unknown')
            print(RULE)
            print()
            for number, (kernel, version, _) in enumerate(install_target.ENVIRONMENTS, 1):
                print(f'[{number}] {kernel} / libcamera {version}')
            print()
            print('[B] Back')
            key = ask('Select environment to install: ')
            if key == 'b':
                if recovery:
                    return None
                break
            if key not in ('1', '2'):
                continue
            kernel = install_target.ENVIRONMENTS[int(key)-1][0]
            selected = install_target.target(sensor, kernel)
            if recovery and (recovery.get('manifest') != common.sha256(bundle / 'manifest.json') or
                             recovery.get('choice') != selected['id'] or recovery.get('target_kernel') != kernel):
                return operation_result('install', sensor, 'blocked', 'Select the original environment or restore its backup.')
            return install_environment(bundle, catalog, selected, actual)


def install_environment(bundle, catalog, selected, actual):
    sensor = selected['sensor']
    view = package_view(catalog, selected['kernel'], selected['id'], sensor)
    report = cli.scan(view, sensor, 'install')
    plan = deploy.make_plan(bundle, view, sensor, 'install', report)
    values = install_target.environment_values(actual, view, selected)
    for key, value in values['target'].items():
        print(f"{key}: actual {values['actual'][key] or 'unknown'} / target {value}")
    fields = dict(selection=selected, actual=actual, comparison=values, findings=plan['findings'])
    if plan['blocked']:
        reason = ', '.join(f['code'] for f in plan['findings'] if f['severity'] == 'BLOCK')
        return operation_result('install', sensor, 'blocked', 'Installation blocked. ' + reason, error=reason, **fields)
    ok, receipt = run_reviewed(bundle, sensor, selected, plan)
    fields['runtime_validation'] = receipt
    if not ok:
        reason = receipt.get('detail') or receipt.get('error') or str(receipt.get('findings', 'Unknown error'))
        return operation_result('install', sensor, 'failed', 'Installation failed. ' + reason, error=reason, **fields)
    if plan['prepare_only']:
        message = 'Files prepared for ' + selected['kernel'] + '. Activation pending until the target kernel boots.'
    else:
        changed = [e for e in receipt.get('changes', []) if e['component'] != 'selection']
        message = ('Installed.' if changed else 'Already installed.') + (' Restart required.' if receipt['needs_reboot'] else ' Restart not required.')
        message += (' Runtime pending: ' + plan['runtime_pending']) if plan['runtime_pending'] else ' Runtime verified.'
    if receipt.get('backup_id'):
        message += ' Backup ID: ' + receipt['backup_id'] + '.'
    if os.geteuid() != 0 and Path(bundle).resolve() == terminal_preview.INSTALLED:
        message += terminal_install_note(True)
    return operation_result('install', sensor, 'completed', message, backup_id=receipt.get('backup_id'), **fields)


def current(bundle, catalog, progress=lambda message: None):
    progress('[1/4] Checking platform, kernel and active driver ...')
    report = cli.scan(catalog, 'auto')
    sensor = report['sensor_state'].get('active_sensor')
    progress('[2/4] Verifying the installed camera runtime ...')
    rows = options(bundle, catalog, sensor, installed_only=True) if sensor else []
    ready = [r for r in rows if r['ready']]
    receipt = report.get('management', {}).get('receipt') or {}
    runtime = receipt.get('runtime_stack_id') if receipt.get('sensor') == sensor else None
    # Unprivileged desktop sessions can also use their own last confirmed installation.
    remembered = None
    if sensor and not runtime:
        for path in sorted(report_dir().glob('ecm-operation-*/operation.json'), reverse=True)[:20]:
            try:
                record = json.loads(path.read_text())
            except (ValueError, OSError):
                continue
            if not isinstance(record, dict) or not isinstance(record.get('runtime_validation'), dict) or not isinstance(record.get('selection'), dict):
                continue
            transaction = record['runtime_validation']
            if (record.get('action') == 'install' and record.get('result') == 'completed' and
                    record.get('sensor') == sensor and transaction.get('kernel') == platform.release()):
                remembered = (record.get('selection') or {}).get('selected')
                break
    loaded = report['module'].get('loaded_srcversion')
    def preference(row):
        target = select_target(catalog, platform.release(), row['id'])
        matching = target['profiles'][sensor].get('module_srcversion') == loaded
        return (matching, row['id'] == remembered or bool(runtime and target['runtime']['stack_id'] == runtime))
    selected = max(ready, key=preference, default=None)
    if selected:
        view = select_target(catalog, platform.release(), selected['id'], sensor=sensor)
        report = cli.scan(view, sensor)
    progress('[3/4] Reading the bound camera and linear RAW modes ...')
    observed = mode_preview.inventory(sensor, report['sensor_state'].get('bindings', {}).get(sensor, []))
    return report, observed, rows, selected


def preview_progress(message):
    print(message, end='' if message.endswith(' ...') else '\n', flush=True)


def preview_page(bundle, catalog):
    last = None
    while True:
        page('Home > Preview > Mode')
        try:
            report, observed, rows, selected = current(bundle, catalog)
        except (OSError, RuntimeError, ValueError):
            report = {'sensor_state': {}, 'module': {}, 'busy': False}
            observed, rows, selected = {'raw_modes': []}, [], None
        sensor = report['sensor_state'].get('active_sensor')
        profile = mode_preview.product_profile(catalog, platform.release(), sensor, report['module'])
        if not sensor:
            recognizable = []
            for name in ('gc2093', 'imx675'):
                module = Path('/sys/module') / name
                loaded = {'loaded_version': common.read_text(module/'version').strip(),
                          'loaded_srcversion': common.read_text(module/'srcversion').strip()}
                active = mode_preview.product_profile(catalog, platform.release(), name, loaded)
                if not loaded['loaded_srcversion']:
                    loaded = report['module']
                    active = mode_preview.product_profile(catalog, platform.release(), name, loaded)
                if mode_preview.profile_matches(active, loaded):
                    recognizable.append(active)
            if len(recognizable) == 1:
                profile = recognizable[0]
        fixed = bool(profile and profile.get('fixed_preview_menu'))
        modes = profile['modes'] if profile else []
        qualified = mode_preview.profile_matches(profile, report['module'])
        if sensor == 'imx675' and not fixed and not qualified:
            modes = []
        print('Camera    :', label(sensor))
        print('libcamera :', selected['label'] if selected else 'Unavailable')
        if last:
            print('Last preview:', last)
        print(RULE)
        print()
        if modes:
            for mode in modes:
                w, h = mode_preview.output_size(mode) if fixed else (mode['width'], mode['height'])
                print(f"[{mode['id']}] mode{mode['id']:02d} / {w:4d} x {h:4d} @ {mode['fps'] or 'Auto'} FPS")

            if not fixed and not qualified:
                print('Four-mode driver unavailable. Use [S] for system default preview.')
        elif sensor == 'imx675':
            print('No matching IMX675 mode on the loaded driver. Using system default.')
        print()
        print('[S] System default preview')
        print('[B] Back')
        default = str(modes[0]['id']) if modes else 's'
        key = ask('Select mode [' + default.upper() + ']: ') or default
        if key == 'b':
            return
        mode = next((m for m in modes if str(m['id']) == key), None)
        if key != 's' and mode is None:
            continue
        name = 'System default' if mode is None else f"mode{mode['id']:02d}"
        page('Home > Preview > ' + name)
        try:
            preview_progress('[1/3] Checking camera connection ...')
            report, observed, rows, selected = current(bundle, catalog)
            sensor = report['sensor_state'].get('active_sensor')
            actual_profile = mode_preview.product_profile(catalog, platform.release(), sensor, report['module'])
            qualified = mode_preview.profile_matches(actual_profile, report['module']) and actual_profile == profile
            if not sensor or not selected:
                raise ValueError('Identify the camera and verify a compatible installed runtime.')
            if report['busy']:
                raise ValueError('Close the application using the camera and retry.')
            if mode and not qualified:
                raise ValueError('Load the matching sensor module, or use [S] for system default.')
            result = mode_preview.start(selected['app'],sensor,observed,mode,progress=preview_progress)
        except (ValueError,RuntimeError,OSError) as exc:
            result={'passed':False,'reason':str(exc)}
        logged=log('preview',sensor,result=('observed' if result.get('fps_status') == 'Pending' and result['passed'] else
                          'completed' if result['passed'] else 'failed'),quiet=True,
                   selection={'mode':mode,'runtime':selected,'candidates':rows},verification=result)
        if not result['passed']:
            last=f"{name} failed. {result['reason']} | {report_note(logged)}"
        elif result.get('fps_status') == 'Pending':
            last = f"{name} | Preview observed; {result['reason']} | {report_note(logged)}"
        elif result.get('count_from_summary'):
            last=f"{name} | {result['received_frames']} displayed, {result['dropped']} dropped | Camera released"
        elif result.get('last_frame_index') is not None:
            last=f"{name} | Last frame #{result['last_frame_index']} | Camera released"
        else:
            last=f"{name} | Camera released"
        if result.get('fps_status') == 'Observed':
            last += f" | {result['measured_fps']} FPS (app) | {report_note(logged)}"

def sensor_info_page(catalog, snapshot):
    page('Home > Troubleshoot > Sensor Info')
    info = sensor_info.collect(catalog, snapshot)
    sensor = info['sensor']
    product = info['camera'].split(' / ')[0]
    output = 'RAW' if info['maximum'] != sensor_info.NA else sensor_info.NA
    chip = sensor.upper() if sensor else sensor_info.NA
    target = 'raspberry-pi-5' if info['target_kernel'] != sensor_info.NA else sensor_info.NA
    print(f"[ECM] Sensor Info: product={product} sensor={chip}")
    print(f"[ECM] Package Version: version={info['version']}")
    print(f"[ECM] Connection: connection={'MIPI' if sensor else sensor_info.NA} output={output}")
    print(f"[ECM] Driver Target: platform={target} kernel={info['target_kernel']}")
    print(f"[ECM] Chip ID: expected={info['expected']} detected={info['detected']} status={info['status']}")
    source = 'probe-cache' if info['stage'] == 'probe' else sensor_info.NA
    print(f"[ECM] Chip ID Raw: raw_low={info['raw_low']} raw_high={info['raw_high']}"
          f" stage={info['stage']} source={source}")
    print('[ECM] Probe source:', info['source'])
    print('[ECM] Register snapshot:', info['raw'])
    print(f"[ECM] Bound endpoint: port={info['connector']} lanes={info['lanes']} I2C={info['i2c']}")
    print(f"[ECM] Bound driver: driver={info['driver']} srcversion={info['srcversion']}")
    print('[ECM] Running kernel:', info['kernel'])
    print('[ECM] Max. linear RAW:', info['maximum'])
    ask('[B] Back (Enter): ')


def progress(message):
    print(message, flush=True)


def check_environment(bundle, catalog, trigger, previous=None):
    page('ECM Camera Manager | Startup / Environment Check')
    try:
        report, observed, rows, selected = current(bundle, catalog, progress)
        progress('[4/4] Checking mode, release and diagnostic tools ...')
        result = preflight.inspect(report, selected, observed)
    except (OSError, ValueError, RuntimeError) as exc:
        report = dict(actual={}, sensor_state={}, module={}, boot={}, findings=[])
        observed, rows, selected = {'raw_modes': [], 'reason': str(exc)}, [], None
        result = {'ready': False, 'error': str(exc)}
        progress('Environment check incomplete: ' + str(exc))
    item = log('environment-check',report['sensor_state'].get('active_sensor'),quiet=True,trigger=trigger,previous_report=previous,
               preflight=result,result='ready' if result['ready'] else 'attention')
    progress('Environment check complete. Report ID: '+item['operation_id'] if not item.get('save_failed') else 'Environment check complete. Could not save operation log.')
    return dict(report=report, observed=observed, selected=selected, rows=rows, check=result, id=item['operation_id'], log_saved=not item.get('save_failed'))


def troubleshoot(args, bundle, catalog, snapshot=None, state=None):
    while True:
        page('Home > Troubleshoot')
        key = ask('[1] Environment Check  [2] Installation Logs  [3] Export diagnostics  [4] Restore backup\n[5] Sensor Info  [B] Back: ')
        if key == 'b':
            return
        if key == '1':
            checked = check_environment(bundle, catalog, 'manual-recheck', state['id'] if state else None)
            if state is not None:
                state.update(checked)
            report = checked['report']
            show({'preflight': checked['check'], 'report_id': checked['id'] if checked['log_saved'] else 'Log not saved',
                  'system': report['actual'], 'loaded_module': report['module'], 'boot': report['boot'],
                  'sensor': checked['observed'], 'runtime_candidates': checked['rows'], 'findings': report['findings']})
        if key == '2':
            reports()
        if key == '5':
            sensor_info_page(catalog, (state['report'], state['observed']) if state else snapshot)
        if key in ('3', '4'):
            args2 = argparse.Namespace(**vars(args))
            args2.command = 'diagnose' if key == '3' else 'restore'
            if key == '4':
                print(restore_action(args2, bundle, catalog))
            else:
                cli.execute(args2, bundle, catalog)
        if key in ('1','2','3','4') and sys.stdin.isatty() and sys.stdout.isatty():
            ask('Press Enter to return: ')


def restore_action(args, bundle, catalog):
    if update_state.observe().get('status') == 'busy':
        return operation_result('restore', None, 'blocked', 'An ECM operation holds the installation lock. Retry after it finishes.')
    try:
        code = cli.execute(args, bundle, catalog)
    except KeyboardInterrupt:
        return operation_result('restore', None, 'cancelled', 'Restore interrupted. Recheck before retrying.', backup_id=args.backup)
    except (OSError, RuntimeError, ValueError) as exc:
        return operation_result('restore', None, 'failed', 'Restore failed. ' + str(exc), error=str(exc), backup_id=args.backup)
    if getattr(args, 'restore_cancelled', False):
        return operation_result('restore', None, 'cancelled', 'Restore cancelled. Original backup retained.', backup_id=args.backup)
    if code:
        return operation_result('restore', None, 'failed', 'Restore did not complete. Check authorization and retry.', backup_id=args.backup)
    return 'Restore review closed. Check the current update status.'


def home(args, bundle, catalog):
    notice = None
    state = check_environment(bundle,catalog,'startup')
    while True:
        try:
            report,observed,selected=state['report'],state['observed'],state['selected']
            sensor = report['sensor_state'].get('active_sensor')
            actual = report['actual']
            largest = max(observed['raw_modes'], key=lambda m: m['width']*m['height'], default=None)
            page('Home')
            print(f'ECM Camera Manager | Raspberry Pi | {__version__}')
            if notice:
                print(notice)
                notice = None
            print('Camera Setup     :', label(sensor), '| MIPI CSI-2 direct' if sensor else '')
            if sensor:
                for node in report['boot'].get('live_nodes', []):
                    if node['sensor'] == sensor:
                        connector = 'CAM1' if '/rp1/i2c@80000/' in node['path'] else node['path']
                        count = len(node.get('data_lanes', []))
                        print('  Bound endpoint :', connector, '|', f'{count} lanes' if count else 'Lanes not verified')
            print('Max. Resolution  :', f"{largest['width']} x {largest['height']} (driver RAW{largest['bits']})" if largest else 'Not verified')
            print('Package Status   :', report.get('management', {}).get('status', 'Installation not verified'))
            try:
                activation = install_target.summary()
                if activation:
                    print('Selected target  :', activation['target']['kernel'], activation['target']['sensor'],
                          '|', activation['status'], '| Report ID:', activation['report_id'] or 'pending')
            except (OSError, KeyError, ValueError) as exc:
                print('Selected target  : Cannot inspect activation record:', exc)
            print('System')
            for name, field in [('Platform','model'), ('OS','os_name'), ('Kernel','kernel'), ('libcamera','libcamera_version')]:
                print(' ', name.ljust(16), ':', actual.get(field) or 'Not verified')
            print('  Preview App      :', actual.get('app') or 'Not verified', actual.get('app_version') or '')
            print('Status')
            print('  System Check     :','Ready' if state['check']['ready'] else 'Review Environment Check','| Report ID:',state['id'] if state['log_saved'] else 'Log not saved')
            print('  Camera Device    :', label(sensor))
            status=update_state.observe()
            phase=status.get('status')
            shortcut=''
            if phase in ('busy','incomplete','unavailable'):
                shortcut='[R] Recheck\n'
                if phase=='busy': print('Update status    : Busy | An ECM operation holds the installation lock.')
                elif phase=='incomplete':
                    print('Update status    : Last update incomplete')
                    if status.get('backup'):
                        print('Original backup  :', status['backup'])
                        if status.get('edition') == 'general':
                            shortcut += '[U] Restore original backup\n'
                else:
                    print('Update status    : Cannot inspect the installation status.', status.get('error', ''))
                    print('Original records retained. Recheck or inspect Troubleshoot before making changes.')
            menu_divider()
            key = ask(shortcut+'[1] Install / Switch Camera\n[2] Preview\n[3] Troubleshoot\n[0] Exit\nSelect: ')
            if key == '0':
                return 0
            if key=='r' and shortcut:
                state=check_environment(bundle,catalog,'recovery-recheck',state['id'])
                status=update_state.observe()
                phase=status.get('status')
                if phase=='incomplete': key='1'
                elif phase=='unavailable':
                    notice = operation_result('recovery', None, 'blocked',
                                              'Cannot verify the update record. Original records retained.',
                                              error=status.get('error') or 'Record unavailable', previous_report=state['id'])
            if key in ('1', 'u'):
                status = update_state.observe()
                phase = status.get('status')
                if key == 'u' and not (phase == 'incomplete' and status.get('edition') == 'general' and status.get('backup')):
                    continue
                if phase=='incomplete' and status.get('edition')!='general':
                    notice='Reopen the Manager edition that started this update to resume or restore it.'
                    continue
                if phase=='incomplete' and (key == 'u' or status.get('action')=='restore'):
                    restored=argparse.Namespace(**vars(args))
                    restored.command='restore'
                    restored.backup=status['backup']
                    notice = restore_action(restored, bundle, catalog)
                    state=check_environment(bundle,catalog,'after-restore',state['id'])
                    continue
                notice = install(bundle, catalog, status) if phase=='incomplete' else install(bundle,catalog)
                if notice and notice.startswith(('Installed.', 'Already installed.', 'Update resumed.', 'Files prepared for')):
                    state=check_environment(bundle,catalog,'after-install',state['id'])
            if key == '2':
                preview_page(bundle, catalog)
            if key == '3':
                troubleshoot(args, bundle, catalog, (report, observed),state)
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print('Cancelled')
        except (OSError, ValueError, RuntimeError) as exc:
            notice = operation_result('manager', None, 'failed', str(exc), error=str(exc))
