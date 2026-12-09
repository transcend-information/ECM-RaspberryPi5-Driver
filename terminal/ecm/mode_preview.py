"""Inspect the bound sensor subdevice and run explicit linear viewfinder modes."""
import os
import re
import time
import threading
from pathlib import Path

from . import common, desktop_camera
from .camera import preview


def inventory(sensor, bindings, root=Path('/'), runner=common.run):
    result = {'sensor': sensor, 'raw_modes': [], 'node': None, 'reason': ''}
    if not sensor or len(bindings) != 1:
        result['reason'] = 'A single bound sensor is required'
        return result
    nodes = []
    for node in common.mapped(root, '/sys/class/video4linux').glob('v4l-subdev*'):
        name = common.read_text(node / 'name').strip().split()
        device = node / 'device'
        if device.is_symlink():
            matches = bool(name and (name[0] == sensor or (sensor == 'imx675' and name[0] == 'ecm300-imx675')) and device.resolve().name == bindings[0])
        else:
            matches = name[:2] == [sensor, bindings[0]]
        if matches:
            nodes.append('/dev/' + node.name)
    if len(nodes) != 1:
        result['reason'] = 'Matching sensor subdevice not identified'
        return result
    result['node'] = nodes[0]
    def ctl(*args):
        if root != Path('/') and runner is common.run:
            raise ValueError('No fixture enumeration')
        out = runner(['v4l2-ctl', '-d', nodes[0], *args], timeout=5)
        if out['returncode'] != 0:
            raise ValueError('Subdevice enumeration failed: ' + (out['stderr'].strip() or args[0]))
        return out['stdout']
    try:
        controls = ctl('--list-ctrls')
        for line in controls.splitlines():
            if 'wide_dynamic_range' in line and not re.search(r'\bvalue=0\b', line):
                raise ValueError('Sensor WDR is enabled or unknown')
        codes = ctl('--list-subdev-mbus-codes', 'pad=0')
        for code, depth in re.findall(r'(0x[0-9a-fA-F]+).*?S(?:RGGB|BGGR|GBRG|GRBG)(\d+)_', codes):
            sizes = ctl('--list-subdev-framesizes', 'pad=0,code=' + code)
            for w, h, w2, h2 in re.findall(r'Size Range:\s*(\d+)x(\d+)\s*-\s*(\d+)x(\d+)', sizes):
                if (w, h) != (w2, h2):
                    continue
                intervals = runner(['v4l2-ctl', '-d', nodes[0], '--list-subdev-frameintervals',
                                    f'pad=0,code={code},width={w},height={h}'], timeout=5)
                fps = re.findall(r'\(([\d.]+) fps\)', intervals['stdout']) if intervals['returncode'] == 0 else []
                result['raw_modes'].append({'width': int(w), 'height': int(h), 'bits': int(depth),
                                            'fps': [float(rate) for rate in fps]})
        if not result['raw_modes']:
            raise ValueError('No discrete linear Bayer size enumerated')
    except (ValueError, OSError) as exc:
        result.update(raw_modes=[], reason=str(exc))
    return result


def product_profile(catalog, kernel, sensor, loaded=None):
    if loaded:
        for option in catalog['manager']['runtimes']:
            variant = option.get('driver_profiles', {}).get(kernel, {}).get(sensor)
            if variant and profile_matches(variant, loaded):
                return variant if variant.get('modes') else None
    if sensor == 'gc2093':
        profile = catalog['manager']['linear4'].get(kernel)
        if profile:
            return dict(profile, previous_builds=catalog['manager'].get('previous_linear4', {}).get(kernel, []))
        return None
    target = catalog if kernel == catalog['baseline']['kernel'] else catalog.get('kernel_targets', {}).get(kernel, {})
    profile = target.get('profiles', {}).get(sensor)
    return profile if profile and profile.get('modes') else None


def profile_matches(profile, module):
    if not profile:
        return False
    return any(identity.get('module_srcversion') and
               module.get('loaded_srcversion') == identity['module_srcversion'] and
               (module.get('loaded_version') or None) == (identity.get('module_version') or None)
               for identity in [profile, *profile.get('previous_builds', [])])


def output_size(mode):
    return mode.get('preview_width', mode['width']), mode.get('preview_height', mode['height'])


def mode_args(mode):
    w, h = output_size(mode)
    args = ['--viewfinder-mode', f"{mode['width']}:{mode['height']}:10:P",
            '--viewfinder-width', str(w), '--viewfinder-height', str(h)]
    if mode['fps'] is not None:
        args += ['--framerate', str(mode['fps'])]
    return args + ['--hdr', 'off']


def supports(observed, mode):
    return any((m['width'], m['height'], m['bits']) == (mode['width'], mode['height'], 10) and
               (mode['fps'] is None or mode.get('frame_rate_control') == 'vblank' or any(abs(fps - mode['fps']) < 0.15 for fps in m['fps'])) for m in observed['raw_modes'])


def camera_index(listing, sensor):
    indexes = re.findall(r'^\s*(\d+)\s*:\s*' + (r'(?:ecm300-)?imx675' if sensor == 'imx675' else re.escape(sensor)) + r'\s+\[', listing, re.M | re.I)
    if len(indexes) != 1:
        raise ValueError('The active runtime did not enumerate a unique ' + sensor + ' camera')
    return indexes[0]


def preview_argv(app, index, mode):
    args = [app, '--camera', str(index), '-t', '0', '--verbose', '2']
    if mode:
        args += mode_args(mode)
    return args


WINDOW = re.compile(r'Made (?:X/EGL|egl|qt|drm|wayland-egl) preview window', re.I)
FRAME = re.compile(r'\bViewfinder frame (\d+)\b')
RAW = re.compile(r'Selected sensor format:\s*(\d+)x(\d+)-(\w+)')
OUTPUT = re.compile(r'configuring streams: \(0\) (\d+)x(\d+)-YUV420\b')


class LivePreview:
    """Accumulate actual app messages from both pipes before announcing the stream."""
    def __init__(self, mode, progress):
        self.mode = mode
        self.progress = progress
        self.window = False
        self.first_frame = None
        self.raw = self.output = None
        self.announced = False
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.rate_start = self.rate_end = None

    def observe(self, line):
        with self.lock:
            self.window |= bool(WINDOW.search(line))
            frame = FRAME.search(line)
            if frame:
                number = int(frame[1])
                if self.first_frame is None:
                    self.first_frame = number
                if self.announced and self.mode and self.mode.get('frame_rate_control') == 'vblank':
                    sample = (number, time.monotonic())
                    if self.rate_end is None or number != self.rate_end[0] + 1:
                        self.rate_start = sample
                    self.rate_end = sample
            if self.announced:
                return
            raw = RAW.search(line)
            output = OUTPUT.search(line)
            if raw:
                self.raw = raw.groups()
            if output:
                self.output = output.groups()
            if self.window and self.first_frame is not None and matches(self.mode, self.raw, self.output):
                self.announced = True
                self.ready.set()
                self.progress('Preview live. Close the window or press Ctrl+C to return.')


    def cadence(self):
        if self.rate_start is None or self.rate_end is None:
            return None, 0
        seconds = self.rate_end[1] - self.rate_start[1]
        frames = self.rate_end[0] - self.rate_start[0]
        rate = frames / seconds if seconds >= 2.0 and frames >= 30 else None
        return round(rate, 2) if rate is not None else None, round(seconds, 3)


def sensor_timing(node, mode, runner):
    """Read active pad geometry and control values during this preview."""
    snapshot = runner(['v4l2-ctl', '-d', node, '--get-subdev-fmt', 'pad=0',
                       '--get-ctrl=vertical_blanking,horizontal_blanking,pixel_rate'], timeout=3)
    body = snapshot['stdout']
    size = re.search(r'Width/Height\s*:\s*(\d+)/(\d+)', body)
    if snapshot['returncode'] or not size or tuple(map(int, size.groups())) != (mode['width'], mode['height']):
        return {}
    controls = dict(re.findall(r'\b(vertical_blanking|horizontal_blanking|pixel_rate):\s*(\d+)', body))
    if len(controls) != 3:
        return {}
    values = {k: int(v) for k, v in controls.items()}
    total = (mode['width'] + values['horizontal_blanking']) * (mode['height'] + values['vertical_blanking'])
    return dict(values, fps=round(values['pixel_rate'] / total, 3))


def matches(mode, raw, output):
    if not mode:
        return True
    size = (str(mode['width']), str(mode['height']))
    return bool(raw and output and raw[:2] == size and output == tuple(map(str, output_size(mode))) and
                re.fullmatch(r'S?(?:BGGR|RGGB|GBRG|GRBG)10(?:_.*)?', raw[2], re.I))


def measure(run, mode):
    log = run.get('stderr', '') + '\n' + run.get('stdout', '')
    close = re.findall(r'frames displayed (\d+), dropped (\d+)', log)
    frames = [int(n) for n in FRAME.findall(log)]
    count = int(close[-1][0]) if close else max(frames, default=0)
    raw = RAW.findall(log)
    sizes = OUTPUT.findall(log)
    exact = matches(mode, raw[-1] if raw else None, sizes[-1] if sizes else None)
    window = bool(WINDOW.search(log))
    return {'received_frames': count, 'dropped': int(close[-1][1]) if close else None,
            'raw': raw[-1] if raw else None, 'output': sizes[-1] if sizes else None, 'count_from_summary': bool(close),
            'window_observed': window, 'mode_matches': exact, 'output_format': 'YUV420' if sizes else None, 'measured_fps': None,
            'frame_seen': bool(frames or count), 'last_frame_index': max(frames, default=None)}


def ipa_workers():
    workers = set()
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            names = (entry / 'cmdline').read_bytes().split(b'\0')
            if any(arg.rsplit(b'/', 1)[-1] == b'raspberrypi_ipa_proxy' for arg in names[:3]):
                workers.add(int(entry.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return workers


def start(app, sensor, observed, mode, runner=common.run, launch=preview, *, progress=None):
    if not os.environ.get('WAYLAND_DISPLAY') and not os.environ.get('DISPLAY'):
        raise ValueError('Open the Manager in a desktop terminal to use Preview')
    from . import official_runtime
    listing = official_runtime.list_camera(app, sensor, runner, 12)
    if listing['returncode'] != 0:
        raise ValueError('Camera enumeration failed: ' + listing['stderr'][-800:])
    index = camera_index(listing['stdout'] + '\n' + listing['stderr'], sensor)
    if progress:
        progress(' Done')
        progress('[2/3] Matching selected mode ...')
    if mode and not supports(observed, mode):
        raise ValueError('Requested RAW size and frame interval unavailable on the loaded driver')
    args = preview_argv(app, index, mode)
    background = desktop_camera.baseline(observed['node'], sensor, runner) if observed['node'] else {}
    if background is None:
        return {'passed': False, 'release_verified': False, 'reason': 'Camera is busy or its current holders cannot be verified. Close active camera clients and retry.'}
    workers_before = ipa_workers()
    controlled = bool(mode and mode.get('frame_rate_control') == 'vblank')
    timing = {}
    progress = progress or (lambda message: None)
    progress(' Done')
    progress('[3/3] Waiting for first frame')
    live = LivePreview(mode, progress)
    def read_timing():
        try:
            timing.update(sensor_timing(observed['node'], mode, runner))
        except (OSError, ValueError):
            pass
    run = launch(args, on_line=live.observe, ready=live.ready, on_ready=read_timing if controlled else None)
    evidence = measure(run, mode)
    reopened = official_runtime.list_camera(app, sensor, runner, 12)
    try:
        available = reopened['returncode'] == 0 and camera_index(reopened['stdout'] + '\n' + reopened['stderr'], sensor) == index
    except ValueError:
        available = False
    idle = desktop_camera.released(observed['node'], background, runner)
    if background and not desktop_camera.graph_idle(sensor, runner):
        idle = False
    remaining = ipa_workers() - workers_before
    if remaining:
        time.sleep(0.5)
        remaining &= ipa_workers()
    nodes = run.get('camera_nodes', [])
    held_nodes = []
    for node in nodes:
        if not desktop_camera.released(node, background, runner):
            held_nodes.append(node)
    clean = available and idle and not remaining and not held_nodes
    stopped = run['returncode'] == 0 or run.get('user_stopped') and run['returncode'] in (-2, 130)
    frame_confirmed = (evidence['received_frames'] > 0 if evidence['count_from_summary']
                       else run.get('user_stopped') and evidence['frame_seen'])
    passed = bool(stopped and frame_confirmed and evidence['window_observed'] and
                  evidence['mode_matches'] and clean)
    reason = '' if passed else 'Check process exit, negotiated geometry, displayed frames, window and camera release'
    if controlled:
        rate, span = live.cadence()
        requested = mode['fps']
        outside = lambda value: abs(value - requested) > requested * 0.05
        fps_status = 'Pending'
        if run.get('timed_out'):
            passed, reason = False, 'Timed out waiting for the first frame, matching geometry and preview window.'
        elif (rate is not None and outside(rate)) or (timing and outside(timing['fps'])):
            passed, reason, fps_status = False, 'Observed frame rate differs from the request by more than 5%.', 'Mismatch'
        elif passed and rate is None:
            reason = 'Frame rate pending. Keep the preview open for at least two seconds of consecutive frames.'
        elif passed:
            fps_status = 'Observed'
        evidence.update(measured_fps=rate, fps_status=fps_status, requested_fps=requested,
                        measurement_seconds=span, sensor_controls=timing,
                        fps_source='Viewfinder frame sequence and monotonic application log arrival',
                        observed_camera_nodes=nodes, unreleased_nodes=held_nodes)
    if run.get('timed_out'):
        passed, reason = False, 'Timed out waiting for the first frame, matching geometry and preview window. Retry the selected mode.'
    return {**evidence, 'timed_out': bool(run.get('timed_out')), 'passed': passed, 'command': args, 'returncode': run['returncode'],
            'live_announced': bool(live and live.announced), 'first_frame': live.first_frame if live else None,
            'sensor_reenumerated': available, 'sensor_node_idle': idle, 'remaining_ipa_workers': sorted(remaining),
            'release_verified': clean, 'preexisting_idle_services': sorted(background),
            'reason': reason,
            'metadata': run.get('metadata'),
            'log_tail': (run.get('stderr') or run.get('stdout') or '')[-1200:]}
