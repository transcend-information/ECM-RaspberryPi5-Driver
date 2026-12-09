"""Validate the Raspberry Pi OS PiSP userspace for the ECM300 environment."""
import hashlib
import os
from pathlib import Path
import re
import platform

from . import common

APP = '/usr/bin/rpicam-hello'
LIB = '/usr/lib/aarch64-linux-gnu/'
IPA = LIB + 'libcamera/ipa/ipa_rpi_pisp.so'
WORKER = '/usr/libexec/aarch64-linux-gnu/libcamera/raspberrypi_ipa_proxy'
TUNING = '/usr/share/libcamera/ipa/rpi/pisp/imx675.json'
DIGEST = '468ef8ea05e29382f58f8ef2e65429f3b98e94aa666e48b5ca8a361a3cf2fde9'
GC_KERNEL = '6.18.60+rpt-rpi-2712'
GC_TUNING = '/usr/share/libcamera/ipa/rpi/pisp/gc2093.json'
GC_IPA = '/usr/lib/transcend-ecm-camera/gc2093-0.8/ipa/ipa_rpi_pisp.so'
GC_FILES = {GC_TUNING: '5594b40711b00cfebd639c16dd596672941c6b4393b2809d4737fff6ad52f51e',
            GC_IPA: '00504da7df5c395a254f9c12e07349ca1a7cb459f618867264f77d9f18dd152f'}
LIBRARIES = {'libcamera.so.0.8': 'libcamera0.8', 'libcamera-base.so.0.8': 'libcamera0.8',
             'librpicam_app.so.1': 'librpicam-app1', 'libpisp.so.1': 'libpisp1'}


def packaged(root, logical, package):
    """Match the resolved file to the installed Debian package's own checksum."""
    requested = common.mapped(root, logical)
    path = requested.resolve(strict=True)
    # Package binaries and library links must remain in the distribution tree.
    if path.parent != requested.parent.resolve() or not path.is_file():
        raise ValueError('Unexpected package file path: ' + logical)
    relative = path.relative_to(root).as_posix()
    info = common.mapped(root, '/var/lib/dpkg/info')
    for suffix in (':arm64.md5sums', '.md5sums'):
        manifest = info / (package + suffix)
        if manifest.is_file():
            for line in manifest.read_text().splitlines():
                fields = line.split(None, 1)
                if len(fields) == 2 and fields[1] == relative:
                    if fields[0] == hashlib.md5(path.read_bytes()).hexdigest():
                        return
                    raise ValueError('Installed package checksum differs: ' + logical)
    raise ValueError(package + ' does not provide the installed ' + logical)


def output(runner, argv):
    result = runner(argv, timeout=10)
    text = result['stdout'] + '\n' + result['stderr']
    if (result['returncode'] or result.get('truncated') or result.get('timed_out')
            or 'not found' in text or 'undefined symbol:' in text):
        raise ValueError('Dependency or execution check failed for ' + str(argv[-1]))
    return text


def distribution_libraries(text, root, required=()):
    found = dict(re.findall(r'^\s*(\S+)\s+=>\s+(/\S+)', text, re.M))
    if any(path.startswith('/usr/local/') for path in found.values()):
        raise ValueError('Unexpected distribution library resolution under /usr/local')
    for name in LIBRARIES:
        if name in found or name in required:
            expected = common.mapped(root, LIB + name).resolve()
            if name not in found or common.mapped(root, found[name]).resolve() != expected:
                raise ValueError('Unexpected distribution library resolution: ' + name)


def check(runtime, root, runner):
    """Keep a deployable missing tuning separate from a ready live runtime."""
    root = Path(root)
    try:
        if root == Path('/') and any(os.environ.get(k) for k in runtime['override_variables']):
            raise ValueError('Camera library or IPA environment overrides are active')
        packaged(root, APP, 'rpicam-apps-core')
        for soname, package in LIBRARIES.items():
            packaged(root, LIB + soname, package)
        for path, package in ((IPA, 'libcamera-ipa'), (IPA + '.sign', 'libcamera-ipa'),
                              (WORKER, 'libcamera-ipa')):
            packaged(root, path, package)
        plugin = LIB + 'rpicam-apps-preview/wayland-egl-preview.so'
        packaged(root, plugin, 'rpicam-apps-preview')
        app = common.mapped(root, APP)
        if not os.access(app, os.X_OK) or not os.access(common.mapped(root, WORKER), os.X_OK):
            raise ValueError('The distribution hello or IPA worker is not executable')
        libs = output(runner, ['ldd', '-r', str(app)])
        distribution_libraries(libs, root, LIBRARIES)
        for path in (IPA, WORKER, plugin):
            # Preview plugins import symbols from the application. Check their NEEDED
            # libraries here; the actual window and first frame are verified by Preview.
            linked = output(runner, ['ldd', str(common.mapped(root, path))])
            distribution_libraries(linked, root)
        version = output(runner, [str(app), '--version'])
        if (not re.search(r'^libcamera (?:build|version):\s*v?0\.8\.0(?:\+[^\s]+)?\s*$', version, re.M)
                or not re.search(r'^rpicam-apps (?:build|version):\s*v?1\.15\.\d+\b', version, re.M)):
            raise ValueError('Expected rpicam-apps 1.15.x and libcamera 0.8.0')
        gc = any(entry['target'] == GC_IPA for entry in runtime.get('files', []))
        expected = GC_FILES if gc else {TUNING: DIGEST}
        verified = {}
        for logical, digest in expected.items():
            path = common.mapped(root, logical)
            if path.is_file() and not path.is_symlink() and common.sha256(path) == digest:
                verified[logical] = digest
        if gc and GC_IPA in verified:
            private = common.mapped(root, GC_IPA)
            if {p.name for p in private.parent.iterdir()} != {private.name}:
                raise ValueError('Unexpected file or signature in the private GC2093 IPA directory')
            distribution_libraries(output(runner, ['ldd', '-r', str(private)]), root)
        ready = verified == expected
        return dict(ready=ready, deployable=True, provider='raspberry-pi-os', hello=APP,
                    applications=[APP], soname='libcamera.so.0.8', version=version.strip(),
                    verified_files=verified, changes=[],
                    reason=('Raspberry Pi OS ABI and sensor components verified' if ready else
                            'Install supplied camera components: ' + ', '.join(k for k in expected if k not in verified)))
    except (OSError, ValueError) as exc:
        return dict(ready=False, deployable=False, provider='raspberry-pi-os',
                    hello=APP, changes=[], verified_files={}, reason=str(exc))


def gc_environment(app, camera=None, *, kernel=None, root=Path('/'), runner=common.run):
    """Opt one official preview process into the ECM100 helper on its bound GC2093."""
    if app != APP or (kernel or platform.release()) != GC_KERNEL:
        return None
    driver = common.mapped(root, '/sys/bus/i2c/drivers/gc2093')
    devices = list(driver.glob('*-0037'))
    module = common.mapped(root, '/sys/module/gc2093')
    if (len(devices) != 1 or common.read_text(module / 'srcversion') != 'B2F32218FD06B1E24710D2D'
            or common.read_text(module / 'version') != 'ecm100-linear4.20261126.2'):
        return None
    from .manifest import load_manifest
    from .catalog import package_view
    bundle = Path(__file__).resolve().parents[1]
    view = package_view(load_manifest(bundle, verify=False), GC_KERNEL, 'system-08', 'gc2093')
    if not check(view['runtime'], root, runner)['ready']:
        return None
    env = dict(os.environ, LIBCAMERA_IPA_MODULE_PATH=str(common.mapped(root, GC_IPA).parent))
    if camera is not None:
        from .mode_preview import camera_index
        if not str(camera).isascii() or not str(camera).isdecimal():
            return None
        listing = runner([app, '--list-cameras'], env=env, timeout=10)
        try:
            index = camera_index(listing['stdout'] + '\n' + listing['stderr'], 'gc2093')
        except ValueError:
            return None
        if listing['returncode'] or int(index) != int(camera):
            return None
    return env


def list_camera(app, sensor, runner, timeout, *, root=Path('/'), kernel=None):
    env = gc_environment(app, root=root, kernel=kernel, runner=runner) if sensor == 'gc2093' else None
    return runner([app, '--list-cameras'], timeout=timeout, **({'env': env} if env else {}))
