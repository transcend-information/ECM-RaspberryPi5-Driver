"""Real subprocess checks for bounded command collection and cancellation."""
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from ecm.common import run


class CommandRunnerTests(unittest.TestCase):
    def test_noisy_dual_stream_is_drained_without_disk_spooling(self):
        code = "import os\nfor _ in range(2048):\n os.write(1,b'A'*4096)\n os.write(2,b'B'*4096)\n"
        with patch("ecm.common.tempfile.TemporaryFile", side_effect=AssertionError("output spooled to disk")):
            result = run([sys.executable, "-u", "-c", code], timeout=15)
        self.assertEqual(result["returncode"], 0)
        self.assertFalse(result["timed_out"])
        self.assertTrue(result["truncated"])
        self.assertEqual(result["stdout"], "A" * (256 * 1024) + "\n[output truncated]\n")
        self.assertEqual(result["stderr"], "B" * (256 * 1024) + "\n[output truncated]\n")

    def test_timeout_returns_promptly_with_partial_output(self):
        started = time.monotonic()
        result = run([sys.executable, "-u", "-c",
                      "import time; print('before-timeout',flush=True); time.sleep(30)"], timeout=1)
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(result["returncode"], 124)
        self.assertTrue(result["timed_out"])
        self.assertIn("before-timeout", result["stdout"])

    def test_missing_command_is_reported_without_throwing(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run([str(Path(directory) / "ecm-no-such-command")])
        self.assertEqual(result["returncode"], 127)
        self.assertTrue(result["missing"])
        self.assertFalse(result["timed_out"])

    def test_nonzero_return_and_both_small_streams_are_preserved(self):
        result = run([sys.executable, "-u", "-c",
                      "import sys; print('stdout'); print('stderr',file=sys.stderr); sys.exit(7)"])
        self.assertEqual(result["returncode"], 7)
        self.assertEqual(result["stdout"].strip(), "stdout")
        self.assertEqual(result["stderr"].strip(), "stderr")
        self.assertFalse(result.get("truncated", False))

    @unittest.skipUnless(os.name == "posix", "POSIX process-group cleanup")
    def test_child_exit_with_descendant_holding_pipe_is_bounded_and_killed(self):
        code = ("import subprocess,sys\n"
                "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])\n"
                "print(child.pid,flush=True)\n")
        started = time.monotonic()
        result = run([sys.executable, "-u", "-c", code], timeout=1)
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(result["returncode"], 124)
        self.assertTrue(result["timed_out"])
        self.assertFalse(result.get("cleanup_incomplete", False))
        pid = int(result["stdout"].strip())
        # An orphaned process may briefly remain a zombie before PID1 reaps it.
        status = Path("/proc") / str(pid) / "stat"
        try:
            state = status.read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            # PID1 may reap the child before or during this read; both mean gone.
            pass
        else:
            self.assertEqual(state, "Z", "descendant still running after group cancellation")


if __name__ == "__main__":
    unittest.main()

