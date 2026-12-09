"""Private preview teardown fix for the verified Bookworm sensor stacks."""
import os
import platform
import re
from pathlib import Path

from . import common

CHOICE = 'imx675-sensorinfo1-k612-0.5.2'
KERNEL = '6.12.25+rpt-rpi-2712'
SRCVERSION = '8B9E6299D2832B317E78F1D'
VERSION = '1.0.1-sensorinfo1-k612'
STACKS = {
    'imx675': (VERSION, SRCVERSION, CHOICE),
    'gc2093': ('ecm100-linear4.20261126.2', '613CF736EB5817C203F50A8', 'compat-0.5.2'),
}
SONAME = 'rpicam_app.so.1.7.0'
SOURCE = 'runtime/hello-k612/' + SONAME
SHA256 = '0b44efdbca8ac054d0c514d2a1cea02ec85fd87e74a4b91974d08b9115eaedde'
HOST_SHA256 = 'bd591a379f28ba9f7d11cb885a604f99ad5b0a0f6a0ee54d6b070901ebc3ea05'
APP_SHA256 = '41725aa14a72bc4e7d633940666c207379bc85924644766b12e8d4b9bf95dc0d'


def dependencies(app, env=None):
    report = common.run(['ldd', '-r', app], timeout=8, env=env)
    output = report['stdout'] + report['stderr']
    if report['returncode'] or 'not found' in output or 'undefined symbol' in output:
        raise RuntimeError('Cannot verify hello dependencies. Check the camera runtime.')
    return {name: Path(path).resolve() for name, path in
            re.findall(r'(\S+) => (/\S+)', output)}


def checked_environment(bundle, catalog, view, app):
    """Check the stock executable and both loader resolutions before opting in."""
    shared = next(r['host'] for r in catalog['manager']['runtimes'] if r['id'] == 'system-08')
    if any(os.environ.get(name) for name in shared['override_variables']):
        return None
    if not app or Path(app).resolve() != Path('/usr/bin/rpicam-hello'):
        return None
    if common.sha256(app) != APP_SHA256:
        return None
    stock = dependencies(app)
    if SONAME not in stock or common.sha256(stock[SONAME]) != HOST_SHA256:
        return None
    private = Path(bundle).resolve() / SOURCE
    if (private.resolve() != private or not private.is_file() or
            list(private.parent.iterdir()) != [private] or common.sha256(private) != SHA256):
        raise RuntimeError('Private preview library failed verification. Reinstall the Manager package.')
    env = dict(os.environ, LD_LIBRARY_PATH=str(private.parent))
    resolved = dependencies(app, env)
    if resolved.get(SONAME) != private:
        raise RuntimeError('The preview process cannot resolve the private camera application library.')
    from .catalog import runtime_paths
    libdir = Path(runtime_paths(view['runtime'])['libdir'])
    for name in ('libcamera.so.0.5', 'libcamera-base.so.0.5'):
        expected = (libdir / name).resolve()
        if stock.get(name) != expected or resolved.get(name) != expected:
            raise RuntimeError('The private preview runtime does not match the installed camera libraries.')
    return env


def preview_environment(app, camera='0'):
    """Return a child-only environment. Driver choice follows the live binding."""
    from . import official_runtime
    if platform.release() == official_runtime.GC_KERNEL:
        return official_runtime.gc_environment(app, camera)
    if (platform.release() != KERNEL or platform.machine() != 'aarch64'
            or Path(app).name not in ('rpicam-hello', 'libcamera-hello')):
        return None
    from .catalog import package_view
    from .deploy import _matches
    from .environment import detect_sensor_state
    from .manifest import load_manifest
    bundle = Path(__file__).resolve().parents[1]
    catalog = load_manifest(bundle, verify=False)
    state = detect_sensor_state(catalog, Path('/'))
    sensor = state.get('active_sensor')
    if sensor not in STACKS or len(state['bindings'][sensor]) != 1:
        return None
    version, srcversion, choice = STACKS[sensor]
    module = Path('/sys/module') / sensor
    if (common.read_text(module / 'version') != version or
            common.read_text(module / 'srcversion') != srcversion):
        return None
    view = package_view(catalog, KERNEL, choice, sensor)
    profile = view['profiles'][sensor]
    if (profile['module_version'], profile['module_srcversion']) != (version, srcversion):
        return None
    if not all(_matches(entry, Path('/')) for entry in view['runtime']['files']):
        return None
    if not camera or not camera.isascii() or not camera.isdecimal():
        return None
    from .mode_preview import camera_index
    listing = common.run([app, '--list-cameras'], timeout=10)
    if listing['returncode']:
        return None
    try:
        index = camera_index(listing['stdout'] + '\n' + listing['stderr'], sensor)
    except ValueError:
        return None
    if int(camera) != int(index):
        return None
    return checked_environment(bundle, catalog, view, app)
