"""Recognize camera handles kept open by idle desktop media discovery on Pi OS."""
import json
import os
from pathlib import Path
import re

CAMERA_NODE = re.compile(r'/dev/(?:video|media|v4l-subdev)[0-9]+')
MEDIA_SERVICES = {'/usr/bin/pipewire', '/usr/bin/wireplumber'}


def holders(node, runner):
    if not node:
        return None
    result = runner(['fuser', node], timeout=6)
    if result['returncode'] == 1 and not result['stdout'] and not result['stderr']:
        return set()
    tokens = result['stdout'].split()
    if result['returncode'] == 0 and tokens and all(s.isdecimal() for s in tokens):
        return set(map(int, tokens))
    return None


def service(pid, proc=Path('/proc')):
    """Bind PID to this user's packaged executable, process start time and open camera nodes."""
    directory = proc / str(pid)
    try:
        exe = str((directory / 'exe').readlink())
        if directory.stat().st_uid != os.getuid() or exe not in MEDIA_SERVICES:
            return None
        start = (directory / 'stat').read_text().rsplit(')', 1)[1].split()[19]
        nodes = set()
        for fd in (directory / 'fd').iterdir():
            try:
                target = str(fd.readlink())
            except FileNotFoundError:
                continue
            if CAMERA_NODE.fullmatch(target):
                nodes.add(target)
        return (exe, start), nodes
    except (OSError, IndexError):
        return None


def graph_idle(sensor, runner):
    """Certify the target's libcamera source and the Pi capture pipeline before accepting holders."""
    result = runner(['pw-dump', '-N', 'Node'], timeout=3)
    if result['returncode'] != 0:
        return False
    try:
        nodes = json.loads(result['stdout'])
        matched = False
        for obj in nodes:
            if obj.get('type') != 'PipeWire:Interface:Node':
                continue
            info = obj['info']
            props = info['props']
            if props.get('media.class') != 'Video/Source':
                continue
            sensor_node = props.get('api.libcamera.path','').split('/')[-1].split('@')[0] == sensor
            capture_node = props.get('api.v4l2.cap.driver') in ('rp1-cfe', 'pispbe')
            if sensor_node or capture_node:
                if info.get('state') not in ('suspended', 'idle'):
                    return False
                matched |= sensor_node
        return matched
    except (ValueError, KeyError, AttributeError, TypeError):
        return False


def baseline(node, sensor, runner):
    pids = holders(node, runner)
    if pids == set():
        return {}
    if not pids:
        return None
    services = {pid: service(pid) for pid in pids}
    if not all(v and node in v[1] for v in services.values()) or not graph_idle(sensor, runner):
        return None
    return services


def released(node, before, runner):
    pids = holders(node, runner)
    if not pids:
        return pids == set()
    for pid in pids:
        current = service(pid)
        prior = before.get(pid)
        if not prior or node not in prior[1] or not current or current[0] != prior[0]:
            return False
    return True
