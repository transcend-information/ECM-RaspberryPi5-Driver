"""Read a bound device's probe cache. Opening this page never opens a camera or I²C bus."""
from contextlib import ExitStack
import errno
import os
from pathlib import Path
import platform
import re

from . import common

NA = 'Not available'
MODELS = {'gc2093': 'ECM100 / GC2093', 'imx675': 'ECM300 / IMX675'}
CHIP_FIELDS = ('expected', 'detected', 'raw', 'status')
ATTRS = ('ecm_chip_id_expected', 'ecm_chip_id', 'ecm_chip_id_raw', 'ecm_chip_id_status')


def binding(root, catalog):
    """Require the I²C driver link and its device backlink to identify the same kobject."""
    base = root / 'sys/bus/i2c'
    found = []
    for sensor in MODELS:
        name = catalog['profiles'][sensor]['module_name']
        driver = base / 'drivers' / name
        for link in driver.glob('*-*'):
            if not re.fullmatch(r'[0-9]+-[\da-fA-F]{4}', link.name):
                continue
            device = base / 'devices' / link.name
            if not link.samefile(device) or not (device / 'driver').samefile(driver):
                raise ValueError('Device binding changed')
            found.append((sensor, name, device))
    if len(found) != 1:
        raise ValueError('Multiple supported devices bound' if found else 'No supported device bound')
    return found[0]


def endpoint(device, root):
    node = (device / 'of_node').resolve(strict=True)
    dt = (root / 'sys/firmware/devicetree/base').resolve(strict=True)
    controller = '/' + node.parent.relative_to(dt).as_posix()
    port = NA
    for index in (0, 1):
        symbol = 'i2c_csi_dsi' + str(index)
        if common.read_text(dt / '__symbols__' / symbol) == controller:
            port = 'CAM' + str(index)
            break
    if port == NA and controller.endswith('/rp1/i2c@80000'):
        port = 'CAM1'
    lanes = NA
    endpoints = [p for p in node.glob('port*/endpoint*') if p.is_dir()]
    endpoints += [p for p in node.glob('ports/port*/endpoint*') if p.is_dir()]
    if len(endpoints) == 1:
        try:
            raw = (endpoints[0] / 'data-lanes').read_bytes()
        except OSError:
            raw = b''
        ids = [int.from_bytes(raw[i:i+4], 'big') for i in range(0, len(raw), 4)]
        if raw and len(raw) % 4 == 0 and len(set(ids)) == len(ids) and all(1 <= v <= 4 for v in ids):
            lanes = str(len(ids))
    return port, lanes


def chip_id(value):
    return value if re.fullmatch(r'0x[0-9a-fA-F]{4}', value or '') else None


def attribute_inode(path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return st.st_dev, st.st_ino


def probe_values(device):
    paths = [device / name for name in ATTRS]
    before = [attribute_inode(path) for path in paths]
    with ExitStack() as stack:
        # Keep the old kernfs inodes referenced until all four values have been read.
        values = []
        for path, identity in zip(paths, before):
            if identity is None:
                values.append('')
                continue
            stream = stack.enter_context(path.open(encoding='ascii'))
            st = os.fstat(stream.fileno())
            if (st.st_dev, st.st_ino) != identity:
                raise ValueError('Probe cache changed. Reopen Sensor Info.')
            try:
                values.append(stream.read(256).strip())
            except OSError as exc:
                if exc.errno != errno.ENODATA:
                    raise
                values.append('')
        if [attribute_inode(path) for path in paths] != before:
            raise ValueError('Probe cache changed. Reopen Sensor Info.')
    return values


def imx675_cache(device, policy):
    expected, detected, raw, status = probe_values(device)
    source = 'Per-device probe cache (sysfs, ' + device.name + ')'
    fields = dict(expected=chip_id(expected) or NA, detected='—', source=source)
    if not all((expected, detected, raw, status)) or status == 'NOT_READ':
        return dict(fields, status='Not read', source=source + ' unavailable or incomplete')
    pair = re.fullmatch(r'0x4d12=(0x[0-9a-fA-F]{2}) 0x4d13=(0x[0-9a-fA-F]{2})', raw)
    if (not pair or not chip_id(detected) or expected != policy['expected']
            or int(detected, 16) != int(pair[1] + pair[2][2:], 16)
            or status != ('MATCH' if detected.lower() == expected.lower() else 'MISMATCH')):
        return dict(fields, status='Inconsistent probe cache')
    return dict(fields, detected=detected, raw=raw, raw_high=pair[1], raw_low=pair[2],
                stage='probe', status=status)


def gc2093_cache(device):
    values = probe_values(device)
    expected, detected, raw, status = values
    fields = dict(zip(CHIP_FIELDS, (chip_id(expected) or NA, chip_id(detected) or '—', raw or NA, status or NA)))
    fields['source'] = 'Per-device probe cache (sysfs)' if any(values) else 'Probe cache unavailable'
    pair = re.fullmatch(r'0x03f0=(0x[0-9a-fA-F]{2}) 0x03f1=(0x[0-9a-fA-F]{2})', raw)
    if pair:
        fields.update(raw_high=pair[1], raw_low=pair[2], stage='probe')
    combined = (int(pair[1], 16) << 8) | int(pair[2], 16) if pair else None
    if not all(values) and status.lower() in ('match', 'matched', 'ok'):
        fields['status'] = 'Incomplete probe cache'
    elif status.lower() in ('match', 'matched', 'ok') and (
            not chip_id(expected) or not chip_id(detected) or
            int(expected, 16) != int(detected, 16) or combined != int(detected, 16)):
        fields['status'] = 'Inconsistent probe cache'
    return fields


def raw_from_home(info, snapshot, root):
    """Reuse the most recent Home enumeration only for this matching module and subdevice."""
    if not snapshot:
        return NA
    report, observed = snapshot
    sensor = info['sensor']
    if (info['srcversion'] == NA or report['module'].get('loaded_srcversion') != info['srcversion']
            or report['sensor_state'].get('bindings', {}).get(sensor) != [info['device']]
            or observed.get('sensor') != sensor or not observed.get('node')):
        return NA
    node = root / 'sys/class/video4linux' / Path(observed['node']).name / 'device'
    device = root / 'sys/bus/i2c/devices' / info['device']
    if not node.samefile(device):
        return NA
    largest = max(observed['raw_modes'], key=lambda m: (m['width'] * m['height'], m['bits']), default=None)
    if largest:
        return f"{largest['width']} x {largest['height']} (RAW{largest['bits']})"
    return NA


def collect(catalog, snapshot=None, *, root=Path('/'), kernel=None):
    kernel = kernel or platform.release()
    empty = dict(camera=NA, sensor=None, device=NA, i2c=NA, connector=NA, lanes=NA, driver=NA,
                 version=NA, srcversion=NA, kernel=kernel, maximum=NA, expected=NA, detected='—',
                 raw=NA, raw_low='—', raw_high='—', stage=NA, status=NA, source=NA, target_kernel=NA)
    try:
        sensor, driver, device = binding(root, catalog)
        identity = device.stat()
        module = (device / 'driver/module').resolve(strict=True)
        if not module.samefile(root / 'sys/module' / driver):
            raise ValueError('Driver module identity differs')
        module_identity = attribute_inode(module)
        bus, address = device.name.split('-')
        info = dict(empty, camera=MODELS[sensor], sensor=sensor, device=device.name, driver=driver,
                    i2c=f'bus {bus} / 0x{int(address, 16):02x} ({device.name})',
                    version=common.read_text(module / 'version') or NA,
                    srcversion=common.read_text(module / 'srcversion') or NA)
        target = catalog if kernel == catalog['baseline']['kernel'] else catalog.get('kernel_targets', {}).get(kernel, {})
        original = target.get('profiles', {}).get(sensor, {})
        builds = [original]
        if sensor == 'gc2093':
            builds.append(catalog['manager']['linear4'].get(kernel, {}))
            builds.extend(catalog['manager'].get('previous_linear4', {}).get(kernel, []))
        builds.extend(r.get('driver_profiles', {}).get(kernel, {}).get(sensor, {}) for r in catalog['manager']['runtimes'])
        build = next((b for b in builds if b.get('module_srcversion') == info['srcversion'] and
                      (b.get('module_version') or NA) == info['version']), {})
        if build:
            info['target_kernel'] = kernel
        try:
            info['connector'], info['lanes'] = endpoint(device, root)
        except (OSError, ValueError):
            pass
        if sensor == 'gc2093':
            info.update(gc2093_cache(device))
        else:
            policy = build.get('chip_id_policy')
            if policy and policy.get('srcversion') == info['srcversion']:
                if policy.get('source') == 'imx675-probe-cache':
                    info.update(imx675_cache(device, policy))
                else:
                    info.update(expected=policy['expected'], status='Not read', source=policy['reason'])
        try:
            info['maximum'] = raw_from_home(info, snapshot, root)
        except OSError:
            pass
        if (binding(root, catalog) != (sensor, driver, device) or device.stat().st_ino != identity.st_ino
                or attribute_inode(device / 'driver/module') != module_identity
                or (common.read_text(module / 'version') or NA) != info['version']
                or (common.read_text(module / 'srcversion') or NA) != info['srcversion']):
            raise ValueError('Device binding changed')
        return info
    except (OSError, ValueError) as exc:
        return dict(empty, source=str(exc) if isinstance(exc, ValueError) else 'Device binding unavailable')
