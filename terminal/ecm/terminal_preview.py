"""Select a qualified Manager default for system hello in a desktop shell."""
import fcntl
import os
import platform
import re
import stat
import sys
from pathlib import Path

from . import ecm300_preview, common, environment, hello_runtime, mode_preview, official_runtime
from .catalog import package_view
from .manifest import load_manifest

INSTALLED = Path('/usr/lib/transcend-ecm-terminal')
HOOK = b'[ ! -r /usr/lib/transcend-ecm-terminal/terminal-hello.bash ] || . /usr/lib/transcend-ecm-terminal/terminal-hello.bash'


def enable_for_user(home):
    """Append one guarded source line. Preserve all pre-existing bytes and permissions."""
    path = Path(home) / '.bashrc'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    with os.fdopen(fd, 'r+b') as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError('Expected a regular ~/.bashrc')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = stream.read()
        if HOOK not in before.splitlines():
            stream.write(b'\n' + HOOK + b'\n')
        return 'Terminal mode 0 enabled for this account. Open a new Bash terminal.'


def default_args(app, catalog, kernel, *, root=Path('/'), runner=common.run):
    runtime = next((r for r in catalog['manager']['runtimes']
                    if r['id'] == 'system-08' and kernel in r['kernels']), None)
    options = [r for r in catalog['manager']['runtimes'] if kernel in r['kernels']
               and (r.get('terminal_hello') or {}).get('app') == app]
    shared_app = runtime and runtime['host']['hello'] == app
    distro_app = app == official_runtime.APP and kernel == ecm300_preview.KERNEL
    if not options and not shared_app and not distro_app:
        return [], ''
    state = environment.detect_sensor_state(catalog, root)
    sensor = state['active_sensor']
    if not sensor:
        return [], 'Camera bindings are ambiguous.' if any(state['bindings'].values()) else ''
    module = common.mapped(root, '/sys/module/' + sensor)
    loaded = {'loaded_srcversion': common.read_text(module / 'srcversion').strip(),
              'loaded_version': common.read_text(module / 'version').strip()}
    profile = mode_preview.product_profile(catalog, kernel, sensor, loaded)
    compat = None
    for option in options:
        if sensor in option['sensors']:
            view = package_view(catalog, kernel, option['id'], sensor)
            if mode_preview.profile_matches(view['profiles'][sensor], loaded):
                compat = option
                break
    if distro_app:
        choice = {'gc2093': 'system-08', 'imx675': ecm300_preview.CHOICE}.get(sensor)
        if not choice:
            return [], ''
        view = package_view(catalog, kernel, choice, sensor)
        if not mode_preview.profile_matches(view['profiles'][sensor], loaded):
            return [], ''
        qualified = official_runtime.check(view['runtime'], root, runner)
        if not qualified['ready']:
            return [], qualified['reason']
    if not compat and not shared_app and not distro_app:
        return [], ''
    if not mode_preview.profile_matches(profile, loaded):
        return [], 'The loaded sensor driver has no matching Manager mode 0.'
    mode = next((m for m in profile['modes'] if m['id'] == 0), None)
    if not mode:
        return [], 'The sensor profile has no mode 0.'
    observed = mode_preview.inventory(sensor, state['bindings'][sensor], root, runner)
    if not mode_preview.supports(observed, mode):
        return [], observed['reason'] or 'The bound sensor did not enumerate the required RAW mode.'
    system = next(r['host'] for r in catalog['manager']['runtimes'] if r['id'] == 'system-08')
    if any(os.environ.get(name) for name in system['override_variables']):
        return [], 'A camera runtime override is active.'
    if compat:
        from .deploy import _matches, _runtime_check
        if not all(_matches(e, root) for e in view['runtime']['files']):
            return [], 'Installed compatibility runtime files differ.'
        pair = {'hello': app, 'still': str(Path(app).with_name('rpicam-still'))}
        try:
            _runtime_check(view, {'actual': {'applications': pair}}, root, runner)
        except (OSError, RuntimeError, ValueError) as exc:
            return [], str(exc)
    host = compat['terminal_hello'] if compat else runtime['host']
    if not distro_app:
        version = runner([app, '--version'], timeout=5)
        if version['returncode'] or not all(v in version['stdout'] + version['stderr'] for v in host['version_strings']):
            return [], 'The system application/runtime version differs.'
    listing = official_runtime.list_camera(app, sensor, runner, 10, root=root, kernel=kernel)
    cameras = listing['stdout'] + '\n' + listing['stderr']
    if listing['returncode'] or len(re.findall(r'^\s*\d+\s*:\s*\S+.*?\[', cameras, re.M)) != 1:
        return [], 'The runtime did not enumerate exactly one camera.'
    index = mode_preview.camera_index(cameras, sensor)
    return ['--camera', index, *mode_preview.mode_args(mode)], ''


# rpicam-apps accepts Boost-style long option abbreviations and attached short values.
# Only these switches affect the Manager defaults or need an immediate native dispatch.
NATIVE_OPTIONS = {'--help', '--version', '--list-cameras', '--mode', '--viewfinder-mode', '--no-raw'}
DEFAULT_OPTIONS = {'--camera', '--hdr', '--framerate', '--viewfinder-width', '--viewfinder-height'}
TRACKED = NATIVE_OPTIONS | DEFAULT_OPTIONS | {'--config'}


def requested_options(args):
    options = {}
    index = 0
    while index < len(args):
        token = args[index]
        index += 1
        if token == '--':
            break
        if token.startswith('--'):
            name, equal, value = token.partition('=')
            matches = [name] if name in TRACKED else [key for key in TRACKED if key.startswith(name)]
            if len(matches) != 1:
                continue
            key = matches[0]
            attached = bool(equal)
        elif token.startswith(('-h', '-c')):
            key = '--help' if token.startswith('-h') else '--config'
            value, attached = token[2:], len(token) > 2
        else:
            continue
        if key not in NATIVE_OPTIONS and not attached and index < len(args) and not args[index].startswith('-'):
            value = args[index]
            index += 1
        options[key] = value
    return options


def preview_options(args):
    options = requested_options(args)
    if '--config' in options:
        # The application's config format is long-option=value. Never consume pipes/stdin.
        path = Path(options['--config'] or 'config.txt')
        if not path.is_file():
            return None
        configured = {}
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.partition('#')[0].strip()
            if not line:
                continue
            name, sep, value = line.partition('=')
            if not sep or name.startswith('['):
                return None
            configured['--' + name.strip()] = value.strip()
        options = {**configured, **options}
    if options.keys() & NATIVE_OPTIONS or options.get('--hdr', 'off') not in ('off', 'single-exp'):
        return None
    return options


def launch(app, args, bundle=INSTALLED):
    flags = list(args)
    try:
        options = preview_options(flags)
        if options is not None:
            defaults, reason = default_args(app, load_manifest(bundle, verify=False), platform.release())
            if reason:
                print('ECM: using system preview. ' + reason, file=sys.stderr)
            if defaults:
                pairs = list(zip(defaults[::2], defaults[1::2]))
                camera = options.get('--camera')
                if camera is None or (camera.isascii() and camera.isdecimal() and int(camera) == int(dict(pairs)['--camera'])):
                    flags = [item for pair in pairs if pair[0] not in options for item in pair] + flags
    except (KeyError, ValueError, OSError) as exc:
        print('ECM: using system preview. ' + str(exc), file=sys.stderr)
    requested = requested_options(flags)
    if not requested.keys() & {'--help', '--version', '--list-cameras', '--config'}:
        try:
            ecm300_preview.prepare(app, requested.get('--camera', '0'))
            env = hello_runtime.preview_environment(app, requested.get('--camera', '0'))
        except (OSError, ValueError, RuntimeError) as exc:
            from .manager import log, report_note
            item = log('terminal-preview', None, result='failed', error=str(exc),
                       selection={'mode':requested.get('--viewfinder-mode','system')}, quiet=True)
            raise SystemExit('ECM: ' + str(exc) + ' | ' + report_note(item)) from exc
        if env:
            os.execve(app, [app, *flags], env)
    os.execv(app, [app, *flags])
