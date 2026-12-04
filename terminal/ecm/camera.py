"""User-controlled preview with bounded logging and interrupt cleanup."""
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time

from . import hello_runtime, ecm300_preview


FIRST_FRAME_TIMEOUT = 15.0


def preview(argv, on_line=None, ready=None, on_ready=None):
    result = {"returncode": None, "stdout": "", "stderr": "",
              "timed_out": False, "missing": False, "user_stopped": False}
    camera = argv[argv.index('--camera') + 1] if '--camera' in argv[:-1] else '0'
    result['metadata'] = ecm300_preview.prepare(argv[0], camera)
    try:
        env = hello_runtime.preview_environment(argv[0], camera)
        child = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, bufsize=0,
                                 start_new_session=(os.name == "posix"))
    except OSError as exc:
        result.update(returncode=127, missing=True, stderr=str(exc))
        return result
    streams = {"stdout": bytearray(), "stderr": bytearray()}
    tails = {"stdout": bytearray(), "stderr": bytearray()}
    half_limit = 128 * 1024
    truncated = set()

    def drain(name):
        stream = getattr(child, name)
        pending = b""
        try:
            while True:
                block = stream.read(8192)
                if not block:
                    break
                head_space = half_limit - len(streams[name])
                streams[name].extend(block[:head_space])
                tails[name].extend(block[head_space:])
                if len(tails[name]) > half_limit:
                    del tails[name][:-half_limit]
                    truncated.add(name)
                if on_line:
                    lines = (pending + block).split(b"\n")
                    pending = lines.pop()[-8192:]
                    for line in lines:
                        on_line(line.decode("utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
        finally:
            stream.close()

    readers = [threading.Thread(target=drain, args=(name,), daemon=True) for name in streams]
    for reader in readers:
        reader.start()

    def stop(sig):
        try:
            if os.name == "posix":
                os.killpg(child.pid, sig)
            elif sig == signal.SIGINT:
                child.terminate()
            else:
                child.kill()
        except ProcessLookupError:
            pass

    try:
        if ready is not None:
            deadline = time.monotonic() + FIRST_FRAME_TIMEOUT
            while child.poll() is None and not ready.wait(0.1):
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(argv, FIRST_FRAME_TIMEOUT)
            if ready.is_set() and child.poll() is None:
                nodes = set()
                try:
                    for fd in Path(f'/proc/{child.pid}/fd').iterdir():
                        try:
                            target = os.readlink(fd)
                        except OSError:
                            continue
                        if re.fullmatch(r'/dev/(video|media|v4l-subdev)[0-9]+', target):
                            nodes.add(target)
                except OSError:
                    pass
                result['camera_nodes'] = sorted(nodes)
                if on_ready:
                    on_ready()
        child.wait()
    except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
        result["timed_out"] = isinstance(exc, subprocess.TimeoutExpired)
        result["user_stopped"] = not result["timed_out"]
        stop(signal.SIGINT)
        try:
            child.wait(timeout=5)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            stop(signal.SIGTERM)
            try:
                child.wait(timeout=3)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                stop(signal.SIGKILL if os.name == "posix" else signal.SIGTERM)
                child.wait(timeout=3)
    finally:
        # A crashed launcher must not leave camera children holding pipe handles.
        if child.poll() is None:
            stop(signal.SIGTERM)
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                stop(signal.SIGKILL if os.name == "posix" else signal.SIGTERM)
                child.wait(timeout=3)
        for reader in readers:
            reader.join(timeout=1)
        if any(reader.is_alive() for reader in readers) and os.name == "posix":
            stop(signal.SIGTERM)
            for reader in readers:
                reader.join(timeout=1)
            if any(reader.is_alive() for reader in readers):
                stop(signal.SIGKILL)
                for reader in readers:
                    reader.join(timeout=1)
    result["returncode"] = child.returncode
    for name, data in streams.items():
        marker = b"\n[output truncated]\n" if name in truncated else b""
        result[name] = (data + marker + tails[name]).decode("utf-8", errors="replace")
    return result
