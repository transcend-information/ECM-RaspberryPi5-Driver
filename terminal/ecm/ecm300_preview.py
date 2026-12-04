"""Align only the linked ECM300 embedded-data pads immediately before streaming."""
from pathlib import Path
import platform
import re

from . import common, desktop_camera

KERNEL = '6.18.60+rpt-rpi-2712'
VERSION = '1.0.2-ecm3001'
SRCVERSION = 'AE82220BCAE1266A3378183'
COMPATIBLE = 'transcend,ecm300-imx675'
CHOICE = 'imx675-ecm3001-system-08'
SENSOR = (0x7002, 3260, 1)
DEFAULT = (0x7002, 16384, 1)


def receiver(graph, node):
    entities = {}
    for part in re.split(r'(?m)^- entity \d+: ', graph)[1:]:
        name = part.split(' (', 1)[0]
        found = re.search(r'device node name (/dev/v4l-subdev\d+)\b', part)
        if found:
            if name in entities:
                raise ValueError('Ambiguous media entity: ' + name)
            entities[name] = (found[1], part)
    names = [name for name, (path, _) in entities.items() if path == node]
    if not names:
        return None
    if len(names) != 1 or 'csi2' not in entities:
        raise ValueError('Missing unique CSI-2 entity')
    name = names[0]
    for local, remote, direction, arrow in ((name,'csi2','SOURCE','->'),('csi2',name,'SINK','<-')):
        match = re.search(r'(?ms)^\s*pad1: ' + direction + r'\b(.*?)(?=^\s*pad\d+:|\Z)', entities[local][1])
        links = re.findall(arrow + r' "([^"]+)":(\d+) \[[^\]]*\bENABLED\b', match[1]) if match else []
        if links != [(remote, '1')]:
            raise ValueError('Cannot identify the enabled sensor PAD1 to CSI-2 sink 1 link')
    return entities['csi2'][0]


def command(runner, args):
    r = runner(args, timeout=8)
    if r['returncode'] or r.get('truncated'):
        raise RuntimeError('ECM300 metadata check failed: ' + ' '.join(args) + ' ' + r['stderr'][-240:])
    return r['stdout']


def pads(sensor, csi, runner):
    result = []
    for node, pad in ((sensor,1),(csi,1),(csi,5)):
        text = command(runner,['v4l2-ctl','-d',node,'--get-subdev-fmt',f'pad={pad}'])
        size = re.search(r'Width/Height\s*:\s*(\d+)/(\d+)\b', text)
        code = re.search(r'Mediabus Code\s*:\s*(0x[0-9a-fA-F]+)\b', text)
        if not size or not code:
            raise RuntimeError(f'Cannot read metadata format on {node} pad {pad}')
        result.append((int(code[1],16),int(size[1]),int(size[2])))
    return result


def align(sensor, csi, media, runner, still_bound):
    before = pads(sensor,csi,runner)
    changed = before != [SENSOR]*3
    if changed:
        if before != [SENSOR,DEFAULT,DEFAULT]:
            raise RuntimeError('Unexpected ECM300 metadata format: ' + str(before))
        for node in (media, sensor, csi):
            if desktop_camera.baseline(node,'imx675',runner) is None:
                raise RuntimeError('Camera busy or ownership unknown. Close camera applications and retry.')
        if not still_bound():
            raise RuntimeError('ECM300 device or media link changed. Retry preview.')
        command(runner,['v4l2-ctl','-d',csi,'--set-subdev-fmt','pad=1,width=3260,height=1,code=0x7002'])
        if pads(sensor,csi,runner) != [SENSOR]*3:
            raise RuntimeError('CSI-2 metadata readback failed. Recheck pads 1 and 5.')
    return dict(sensor=sensor,csi=csi,media=media,changed=changed,before=before,verified=[SENSOR]*3)


def prepare(app, camera='0', root=Path('/'), runner=common.run):
    if (platform.release()!=KERNEL or platform.machine()!='aarch64'
            or Path(app).name not in ('libcamera-hello','rpicam-hello','rpicam-still','libcamera-still')
            or not str(camera).isascii() or not str(camera).isdecimal()):
        return None
    module = root/'sys/module/imx675'
    def loaded():
        return (common.read_text(module/'version'),common.read_text(module/'srcversion')) == (VERSION,SRCVERSION)
    if not loaded():
        return None
    listing = runner([app,'--list-cameras'],timeout=10)
    if listing['returncode']:
        raise RuntimeError('Camera enumeration failed before ECM300 metadata check')
    lines = re.findall(r'^\s*' + str(int(camera)) + r'\s*:\s*(\S+)\s+\[([^\n]+)',listing['stdout']+'\n'+listing['stderr'],re.M)
    if len(lines)!=1 or lines[0][0] not in ('imx675','ecm300-imx675'):
        return None
    driver = root/'sys/bus/i2c/drivers/imx675'
    dt = (root/'sys/firmware/devicetree/base').resolve()
    matches = []
    for link in driver.glob('*-001a'):
        device = root/'sys/bus/i2c/devices'/link.name
        identity = '/base/' + (device/'of_node').resolve(strict=True).relative_to(dt).as_posix()
        if '('+identity+')' in lines[0][1]:
            matches.append((link,device))
    if not matches:
        other = re.search(r'\(/base/([^()]+)\)', lines[0][1])
        if other:
            path = (dt / other[1]).resolve()
            if dt in path.parents and (path/'compatible').is_file():
                ids = (path/'compatible').read_bytes().split(b'\0')
                if COMPATIBLE.encode() not in ids:
                    return None
    if len(matches)!=1:
        raise RuntimeError('Cannot match the camera index to a bound ECM300 device')
    link,device = matches[0]
    subdevs = [p for p in (root/'sys/class/video4linux').glob('v4l-subdev*/device') if p.samefile(device)]
    if len(subdevs)!=1:
        raise RuntimeError('Missing unique ECM300 subdevice')
    node = '/dev/'+subdevs[0].parent.name
    def bound():
        return (loaded() and link.samefile(device) and (device/'driver').samefile(driver)
                and subdevs[0].samefile(device)
                and (device/'of_node/compatible').read_bytes()==COMPATIBLE.encode()+b'\0')
    if not bound():
        raise RuntimeError('ECM300 binding or live compatible differs from the selected driver')
    def peer(media):
        return receiver(command(runner,['media-ctl','-d',media,'-p']),node)
    pairs = []
    for path in sorted((root/'dev').glob('media[0-9]*')):
        media = '/dev/'+path.name
        csi = peer(media)
        if csi:
            pairs.append((media,csi))
    if len(pairs)!=1:
        raise RuntimeError('Missing unique ECM300 media link')
    media,csi = pairs[0]
    return align(node,csi,media,runner,lambda: bound() and peer(media)==csi)
