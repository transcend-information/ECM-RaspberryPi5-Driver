"""Public progress for the private ECM transaction. Home only reads these files."""
import json
import os
import re
from pathlib import Path

from . import common

# Both Debian editions share one writer lock and its progress record across package swaps.
PUBLIC = '/var/lib/transcend-ecm-partner-update.json'
LOCK = '/var/lib/transcend-ecm/.operation.lock'


def marker(root):
    try:
        state = json.loads(common.mapped(root, PUBLIC).read_text())
    except FileNotFoundError:
        return {}

    if not isinstance(state, dict):
        raise ValueError('Invalid update record; expected a JSON object')
    status = state.get('status')
    if status == 'busy':
        # Busy is a live lock observation. Preserve recovery details left by older writers.
        state['status'] = 'incomplete' if state.get('action') or state.get('backup') else None
    elif status not in (None, 'incomplete', 'complete', 'restored'):
        raise ValueError('Unrecognized update record status')
    if state.get('status') == 'incomplete':
        action, backup = state.get('action'), state.get('backup')
        if not isinstance(state.get('edition'), str) or not state['edition']:
            raise ValueError('Incomplete update record has no edition')
        if state['edition'] == 'general':
            if action not in ('restore', 'runtime', 'install', 'switch') or state.get('sensor') not in ('gc2093', 'imx675'):
                raise ValueError('Incomplete update record has no valid action or sensor')
            if action != 'restore' and any(not isinstance(state.get(k), str) or not state[k] for k in ('choice','kernel','manifest')):
                raise ValueError('Original package identity is missing from update record')
            if (backup is not None or action == 'restore') and not (isinstance(backup, str) and re.fullmatch(r'[A-Za-z0-9_+-]+', backup)):
                raise ValueError('Invalid original backup ID in update record')
    return state


def lock_identity(info):
    return (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)


def observe(root=Path('/')):
    try:
        try:
            state = marker(root)
        except (ValueError, OSError) as exc:
            state = {'status': 'unavailable', 'error': str(exc)}
        try:
            identity = lock_identity(common.mapped(root, LOCK).stat())
        except FileNotFoundError:
            identity = None
        except PermissionError:
            identity = tuple(state.get('lock', []))
        if identity:
            for line in Path('/proc/locks').read_text().splitlines():
                parts = line.split()
                if len(parts) >= 6 and parts[1:4] == ['FLOCK', 'ADVISORY', 'WRITE']:
                    major, minor, inode = parts[5].split(':')
                    if (int(major,16), int(minor,16), int(inode)) == identity:
                        return {**state, 'status':'busy'}
        return state
    except (OSError, ValueError, TypeError):
        return {'status':'unavailable'}


def write(root, **fields):
    from .deploy import _check_secure_dir
    path = common.mapped(root, PUBLIC)
    _check_secure_dir(path.parent, root)
    common.atomic_json(path, fields, mode=0o644)
