"""User-controlled preview with bounded logging and interrupt cleanup."""
import os
import signal
import subprocess
import threading


def preview(argv):
    result = {"returncode": None, "stdout": "", "stderr": "",
              "timed_out": False, "missing": False, "user_stopped": False}
    try:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, bufsize=0,
                                 start_new_session=(os.name == "posix"))
    except OSError as exc:
        result.update(returncode=127, missing=True, stderr=str(exc))
        return result
    streams = {"stdout": bytearray(), "stderr": bytearray()}
    truncated = set()

    def drain(name):
        stream = getattr(child, name)
        try:
            while True:
                block = stream.read(8192)
                if not block:
                    break
                remaining = 256 * 1024 - len(streams[name])
                streams[name].extend(block[:remaining])
                if len(block) > remaining:
                    truncated.add(name)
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
        child.wait()
    except KeyboardInterrupt:
        result["user_stopped"] = True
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
        result[name] = data.decode("utf-8", errors="replace")
        if name in truncated:
            result[name] += "\n[output truncated]"
    return result
