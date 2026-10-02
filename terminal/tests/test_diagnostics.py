import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile

from ecm import diagnostics as d


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "pi"
        self.root.mkdir()
        self.out = Path(self.temp.name) / "export"
        self.write("/etc/hostname", "private-camera-host\n")
        self.write("/proc/uptime", "130.35 240.20\n")
        self.write("/proc/sys/kernel/random/boot_id", "12345678-1111-2222-3333-123456789abc\n")
        self.write("/sys/firmware/devicetree/base/serial-number", "SERIAL-SECRET\0")
        self.write("/dev/media0", "")
        self.manifest = {"schema_version": 1, "release_id": "test-release", "baseline": {"kernel": "6.12-test", "architecture": "aarch64"},
                         "profiles": {"gc2093": {"sensor": "gc2093", "module_name": "gc2093", "link_frequency_hz": 660000000,
                                                 "files": [{"source": "private/gc2093.c"}]}},
                         "runtime": {"stack_id": "matched-runtime", "source": "secret-source"}}
        self.snapshot = {"timestamp": "2026-10-02T00:00:00Z", "sensor": "gc2093", "action": "check",
                         "actual": {"kernel": "6.12-test", "architecture": "aarch64", "username": "bert_huang", "hostname": "private-camera-host"},
                         "module": {"disk_path": "/lib/modules/6.12-test/gc2093.ko.xz", "loaded_version": "verified", "bindings": ["11-0037"]},
                         "boot": {"live_sensor": "gc2093", "live_frequency_hz": 660000000, "config": "DO-NOT-EXPORT-FULL-CONFIG"},
                         "file_states": [{"component": "driver", "target": "/lib/modules/6.12-test/gc2093.ko.xz", "exists": True, "match": True}],
                         "findings": [{"severity": "WARN", "code": "VERSION_DIFFERENT", "message": {"zh-TW": "版本不同，可繼續", "en": "Version differs; continue."},
                                       "evidence": {"actual": "6.12-test", "expected": "6.12-other"}}]}
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, content):
        path = self.root / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def runner(self, args, timeout=15):
        self.calls.append((args, timeout))
        text = ""
        if args[0] == "dmesg":
            text = ("[ 1.0] unrelated-network-secret\n"
                    "[ 2.0] gc2093 11-0037: chip ID 0x2093 host private-camera-host 172.19.102.170\n"
                    "[ 2.1] gc2093: account bert_huang /home/bert_huang/log 01:23:45:67:89:ab SERIAL-SECRET\n"
                    "[ 2.2] gc2093: password=extremely-private\n"
                    "[ 3.0] network 172.19.0.1 unrelated\n")
        elif args[0] == "media-ctl":
            text = "Media controller\nentity 1: gc2093 11-0037\npad0: RAW10\n"
        elif args[0] == "vcgencmd":
            text = "throttled=0x0\n"
        return {"returncode": 0, "stdout": text, "stderr": "", "timed_out": False, "missing": False}

    def read_archive(self, archive):
        with zipfile.ZipFile(archive) as content:
            return {name: content.read(name) for name in content.namelist()}

    def test_whitelist_redaction_bilingual_and_integrity(self):
        self.snapshot["private_key"] = "MY-PRIVATE-KEY"
        self.snapshot["source_code"] = "MY-SOURCE-CODE"
        self.snapshot["image"] = "MY-IMAGE"
        self.snapshot["environment"] = {"PASSWORD": "FULL-ENV"}
        self.write("/var/lib/transcend-ecm/receipts/001.json", json.dumps({"sensor": "gc2093", "status": "complete",
                   "source": "PRIVATE-C", "files": [{"contents": "PRIVATE-BACKUP"}], "install_boot_id": "RAW-BOOT-SECRET"}))
        self.write("/home/bert_huang/gc2093.c", "HOME-SOURCE-NEVER-COLLECT")
        self.write("/var/backups/ecm-terminal/private-backup", "BACKUP-NEVER-COLLECT")
        archive = d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner)
        members = self.read_archive(archive)
        text = b"\n".join(members.values()).decode()
        for secret in ("MY-PRIVATE-KEY", "MY-SOURCE-CODE", "MY-IMAGE", "FULL-ENV", "PRIVATE-C", "PRIVATE-BACKUP",
                       "RAW-BOOT-SECRET", "HOME-SOURCE-NEVER-COLLECT", "BACKUP-NEVER-COLLECT", "private-camera-host",
                       "bert_huang", "172.19.102.170", "01:23:45:67:89:ab", "SERIAL-SECRET", "extremely-private",
                       "DO-NOT-EXPORT-FULL-CONFIG", "unrelated-network-secret", "12345678-1111-2222-3333-123456789abc"):
            self.assertNotIn(secret, text)
        self.assertIn("版本不同，可繼續", members["summary_zh-TW.txt"].decode())
        self.assertIn("Version differs; continue.", members["summary_en.txt"].decode())
        self.assertIn("11-0037", text)
        self.assertIn("660000000", text)
        self.assertIn("[ 2.0]", members["logs/kernel-camera.txt"].decode())
        self.assertEqual(json.loads(members["collection-status.json"])["result"], "complete")
        for entry in json.loads(members["manifest.json"])["files"]:
            self.assertEqual(hashlib.sha256(members[entry["path"]]).hexdigest(), entry["sha256"])
            self.assertEqual(len(members[entry["path"]]), entry["size"])
        self.assertTrue(Path(str(archive) + ".sha256").read_text().startswith(hashlib.sha256(archive.read_bytes()).hexdigest()))
        self.assertEqual({a[0] for a, _ in self.calls}, {"dmesg", "vcgencmd", "media-ctl"})
        self.assertTrue(all(t <= 15 for _, t in self.calls))

    def test_partial_errors_do_not_discard_report(self):
        self.write("/var/lib/transcend-ecm/receipts/broken.json", "not json")
        def fail(args, timeout=15):
            if args[0] == "dmesg":
                return {"returncode": 1, "stdout": "", "stderr": "Operation not permitted", "missing": False, "timed_out": False}
            if args[0] == "media-ctl":
                return {"returncode": 124, "stdout": "", "stderr": "", "missing": False, "timed_out": True}
            return {"returncode": 127, "stdout": "", "stderr": "command not found", "missing": True, "timed_out": False}
        members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, fail))
        status = json.loads(members["collection-status.json"])
        self.assertEqual(status["result"], "partial")
        self.assertTrue({"failed", "denied", "missing", "timeout"}.issubset({v["status"] for v in status["items"]}))
        self.assertIn("Collection result: partial", members["summary_en.txt"].decode())

    def test_fixture_default_never_executes_host_commands(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError("Host process forbidden")) as popen:
            archive = d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root)
        popen.assert_not_called()
        states = json.loads(self.read_archive(archive)["collection-status.json"])
        self.assertIn("skipped_fixture_host_probe", {x["status"] for x in states["items"]})

    def test_operation_retention_20_and_private_data_excluded(self):
        base = self.root / "var/lib/transcend-ecm/logs"
        base.mkdir(parents=True)
        unrelated = base / "backup-keep.json"
        unrelated.write_text("never-delete")
        self.snapshot["private_key"] = "SHOULD-NOT-PERSIST"
        for i in range(24):
            snapshot = {**self.snapshot, "operation_id": "operation-" + str(i)}
            last = d.save_operation(snapshot, base)
        directories = list(base.glob("ecm-operation-*"))
        self.assertEqual(len(directories), 20)
        self.assertTrue(last.exists())
        self.assertEqual(unrelated.read_text(), "never-delete")
        self.assertEqual(json.loads(last.read_text(encoding="utf-8"))["operation_id"], "operation-23")
        self.assertNotIn("SHOULD-NOT-PERSIST", last.read_text(encoding="utf-8"))
        self.assertTrue((last.parent / "summary_zh-TW.txt").exists())

    def test_operation_retention_byte_budget(self):
        base = self.root / "var/lib/transcend-ecm/logs"
        with mock.patch.object(d, "MAX_OPERATION_BYTES", 20000):
            for i in range(12):
                latest = d.save_operation({**self.snapshot, "operation_id": str(i)}, base)
            total = sum(p.stat().st_size for p in base.rglob("*") if p.is_file())
            self.assertLessEqual(total, 20000)
            self.assertTrue(latest.exists())

    def test_oversize_output_and_snapshot_mark_partial_valid_json(self):
        snapshot = {**self.snapshot, "findings": self.snapshot["findings"] * 8000}
        def noisy(args, timeout=15):
            return {"returncode": 0, "stdout": "gc2093 lots of output\n" * 100000, "stderr": "", "truncated": True,
                    "timed_out": False, "missing": False}
        archive = d.export_diagnostics(self.manifest, snapshot, self.out, self.root, noisy)
        self.assertLess(archive.stat().st_size, d.MAX_REPORT_BYTES)
        members = self.read_archive(archive)
        for name, data in members.items():
            if name.endswith(".json"):
                json.loads(data)
            self.assertLessEqual(len(data), d.MAX_MEMBER_BYTES)
        self.assertEqual(json.loads(members["collection-status.json"])["result"], "partial")
        self.assertIn(b"TRUNCATED", members["logs/kernel-camera.txt"])

    def test_receipt_leaf_symlink_not_read(self):
        target = Path(self.temp.name) / "external.json"
        target.write_text('{"status":"EXTERNAL-SECRET"}')
        link = self.root / "var/lib/transcend-ecm/receipts/leak.json"
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("Host does not permit symlink creation")
        members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner))
        self.assertNotIn(b"EXTERNAL-SECRET", b"\n".join(members.values()))
        self.assertEqual(json.loads(members["collection-status.json"])["result"], "partial")

    def test_collector_exception_preserves_other_checks(self):
        def raised(args, timeout=15):
            if args[0] == "dmesg":
                raise PermissionError("denied")
            return self.runner(args, timeout)
        members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, raised))
        self.assertIn(b"throttled=0x0", members["power-status.txt"])
        self.assertIn(b"gc2093", members["camera-topology.txt"])
        self.assertEqual(json.loads(members["collection-status.json"])["result"], "partial")

    def test_environment_failures_and_runtime_identity_are_retained(self):
        snapshot = {**self.snapshot, "collection_status": {"module_version": {"returncode": 1, "missing": False, "timed_out": False}},
                    "collection_failures": [{"path": "/sys/module/gc2093/version", "reason": "permission"}],
                    "actual": {**self.snapshot["actual"], "libraries": {"libcamera.so.0.5": {
                        "resolved_path": "/usr/local/lib/aarch64-linux-gnu/libcamera.so.0.5.2", "sha256": "abcd"}}},
                    "management": {"status": "managed_changed", "receipt_valid": True, "record_matches": True,
                                   "content_matches": False, "receipt": {"runtime_stack_id": "stack-123", "status": "failed",
                                   "error": "write failure", "rollback": "incomplete"}}}
        members = self.read_archive(d.export_diagnostics(self.manifest, snapshot, self.out, self.root, self.runner))
        saved = json.loads(members["snapshot.json"])
        self.assertEqual(saved["actual"]["libraries"]["libcamera.so.0.5"]["sha256"], "abcd")
        self.assertEqual(saved["management"]["receipt_summary"]["rollback"], "incomplete")
        self.assertEqual(json.loads(members["collection-status.json"])["result"], "partial")

    def test_time_budget_does_not_start_more_commands(self):
        with mock.patch.object(d, "COLLECTION_SECONDS", 0):
            archive = d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner)
        self.assertEqual(self.calls, [])
        status = json.loads(self.read_archive(archive)["collection-status.json"])
        self.assertEqual(status["result"], "partial")
        self.assertIn("skipped_time_limit", {item["status"] for item in status["items"]})

    def test_symlink_guard_branch_without_host_symlink_privilege(self):
        leaf = self.write("/var/lib/transcend-ecm/receipts/marked.json", '{"status":"DO-NOT-READ"}')
        original = Path.is_symlink
        with mock.patch.object(Path, "is_symlink", lambda p: p == leaf or original(p)):
            archive = d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner)
        members = self.read_archive(archive)
        self.assertNotIn(b"DO-NOT-READ", b"\n".join(members.values()))
        self.assertEqual(json.loads(members["collection-status.json"])["result"], "partial")

    def test_explicit_camera_test_keeps_logs_but_never_reads_capture(self):
        self.write("/home/bert_huang/capture.jpg", "PRIVATE-PHOTO-BYTES")
        test_result = {"kind": "capture", "status": "failed", "returncode": 1, "capture_file_valid": False,
                       "human_confirmation": "pending", "stdout": "Camera started on private-camera-host\n",
                       "stderr": "Failed to start streaming: Invalid argument\n", "image": "PRIVATE-PHOTO-BYTES",
                       "capture_file": "/home/bert_huang/capture.jpg"}
        snapshot = {**self.snapshot, "test_result": test_result}
        saved = d.save_operation(snapshot, self.root / "var/lib/transcend-ecm/logs")
        record = json.loads(saved.read_text(encoding="utf-8"))
        self.assertIn("Failed to start streaming", record["test_result"]["application_stderr"])
        members = self.read_archive(d.export_diagnostics(self.manifest, snapshot, self.out, self.root, self.runner))
        self.assertIn(b"Failed to start streaming", members["logs/camera-test.txt"])
        self.assertNotIn(b"PRIVATE-PHOTO-BYTES", b"\n".join(members.values()))
        ops = json.loads(members["logs/operations.json"])
        self.assertEqual(ops[-1]["test_result"]["kind"], "capture")
        self.assertIn("Failed to start streaming", ops[-1]["test_result"]["application_stderr"])

    def account(self, **values):
        return {"uid": 1001, "gid": 1002, "name": "partner_person", "home": "/home/partner_person", "sudo": True, **values}

    def test_calling_account_uses_verified_database_identity_and_ignores_home(self):
        home = str(Path(self.temp.name) / "real-account-home")
        entry = SimpleNamespace(pw_uid=1001, pw_gid=1002, pw_name="partner_person", pw_dir=home)
        sudo = {"SUDO_USER": entry.pw_name, "SUDO_UID": "1001", "SUDO_GID": "1002", "HOME": "/do-not-trust"}
        with mock.patch.object(d, "_POSIX_ACCOUNTS", True), mock.patch.object(d.os, "geteuid", return_value=0, create=True), \
                mock.patch.object(d, "_passwd_record", return_value=entry) as lookup, mock.patch.dict(os.environ, sudo, clear=True):
            result = d._calling_account(Path("/"))
            self.assertEqual(result, self.account(home=home))
            lookup.assert_called_once_with(name="partner_person")
        with mock.patch.object(d, "_POSIX_ACCOUNTS", True), mock.patch.object(d.os, "geteuid", return_value=1001, create=True), \
                mock.patch.object(d, "_passwd_record", return_value=entry) as lookup, mock.patch.dict(os.environ, sudo, clear=True):
            self.assertFalse(d._calling_account(Path("/"))["sudo"])
            lookup.assert_called_once_with(uid=1001)

    def test_sudo_metadata_must_match_all_account_fields(self):
        entry = SimpleNamespace(pw_uid=1001, pw_gid=1002, pw_name="partner_person", pw_dir=str(Path(self.temp.name) / "home"))
        valid = {"SUDO_USER": entry.pw_name, "SUDO_UID": "1001", "SUDO_GID": "1002"}
        bad = [{**valid, "SUDO_UID": "0"}, {**valid, "SUDO_GID": "9999"},
               {**valid, "SUDO_UID": "-1"}, {**valid, "SUDO_USER": "different"},
               {"SUDO_USER": entry.pw_name, "SUDO_UID": "1001"}]
        for environment in bad:
            with self.subTest(environment=environment), mock.patch.object(d, "_POSIX_ACCOUNTS", True), \
                    mock.patch.object(d.os, "geteuid", return_value=0, create=True), \
                    mock.patch.object(d, "_passwd_record", return_value=entry), mock.patch.dict(os.environ, environment, clear=True):
                with self.assertRaises(ValueError):
                    d._calling_account(Path("/"))

    def test_fixture_never_looks_up_host_account_or_home_logs(self):
        with mock.patch.object(d, "_POSIX_ACCOUNTS", True), \
                mock.patch.object(d, "_passwd_record", side_effect=AssertionError("Host lookup forbidden")) as lookup:
            members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner))
        lookup.assert_not_called()
        self.assertNotIn("logs/account-operations.json", members)

    def test_exact_calling_account_logs_projected_redacted_and_other_files_excluded(self):
        account = self.account()
        name = "ecm-operation-20261002T000000Z-0123456789ab"
        base = account["home"] + "/.local/state/transcend-ecm/logs/" + name
        value = {**self.snapshot, "operation_id": "CALLING-ACCOUNT-RECORD", "source_code": "EXCLUDED-SOURCE",
                 "test_result": {"status": "failed", "stderr": "partner_person: Failed to start streaming"}}
        self.write(base + "/operation.json", json.dumps(value))
        self.write(base + "/secret.key", "EXCLUDED-KEY")
        self.write(base + "/capture.jpg", "EXCLUDED-IMAGE")
        self.write(account["home"] + "/unrelated.json", "EXCLUDED-UNRELATED")
        self.write("/home/another/.local/state/transcend-ecm/logs/" + name + "/operation.json",
                   json.dumps({"operation_id": "EXCLUDED-OTHER-USER"}))
        with mock.patch.object(d, "_calling_account", return_value=account):
            members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner))
        records = json.loads(members["logs/account-operations.json"])
        self.assertIn("not proof of installation origin", records["provenance"])
        self.assertEqual(records["records"][0]["operation_id"], "CALLING-ACCOUNT-RECORD")
        self.assertIn("Failed to start streaming", records["records"][0]["test_result"]["application_stderr"])
        text = b"\n".join(members.values()).decode()
        for excluded in ("partner_person", "EXCLUDED-SOURCE", "EXCLUDED-KEY", "EXCLUDED-IMAGE", "EXCLUDED-UNRELATED", "EXCLUDED-OTHER-USER"):
            self.assertNotIn(excluded, text)

    def test_account_log_symlink_and_malformed_record_make_partial(self):
        account = self.account()
        base = account["home"] + "/.local/state/transcend-ecm/logs/"
        leaf = self.write(base + "ecm-operation-20261002T000000Z-0123456789ab/operation.json",
                          '{"operation_id":"SYMLINK-CONTENT-MUST-NOT-BE-READ"}')
        self.write(base + "ecm-operation-20261002T000001Z-0123456789ab/operation.json", "invalid json")
        original = Path.is_symlink
        with mock.patch.object(d, "_calling_account", return_value=account), \
                mock.patch.object(Path, "is_symlink", lambda path: path == leaf or original(path)):
            members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner))
        self.assertNotIn(b"SYMLINK-CONTENT", b"\n".join(members.values()))
        self.assertEqual(json.loads(members["logs/account-operations.json"])["records"], [])
        status = json.loads(members["collection-status.json"])
        self.assertEqual(status["result"], "partial")
        self.assertEqual(sum(item["status"] == "failed" and item["item"].startswith("account-operations/")
                             for item in status["items"]), 2)

    def test_account_logs_keep_only_twenty_recent_records_and_do_not_delete(self):
        account = self.account()
        base = account["home"] + "/.local/state/transcend-ecm/logs/"
        for number in range(24):
            name = "ecm-operation-20261002T000000Z-" + format(number, "012x")
            path = self.write(base + name + "/operation.json", json.dumps({"operation_id": str(number)}))
            os.utime(path.parent, (1000 + number, 1000 + number))
        with mock.patch.object(d, "_calling_account", return_value=account):
            members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner))
        records = json.loads(members["logs/account-operations.json"])["records"]
        self.assertEqual([record["operation_id"] for record in records], [str(n) for n in range(4, 24)])
        self.assertEqual(len(list((self.root / base.lstrip("/")).glob("*/operation.json"))), 24)

    def test_account_log_directory_symlink_never_scanned(self):
        account = self.account()
        directory = self.root / "home/partner_person/.local/state/transcend-ecm/logs"
        original = Path.is_symlink
        with mock.patch.object(d, "_calling_account", return_value=account), \
                mock.patch.object(Path, "is_symlink", lambda path: path == directory or original(path)), \
                mock.patch.object(d.os, "scandir", side_effect=AssertionError("Do not enumerate an untrusted directory")):
            collection = d._Collection(d._Redactor())
            d._collect_account_records(collection, self.root, account)
        self.assertEqual(collection.members, {})
        self.assertTrue(any(item["item"] == "account-operations" and item["status"] == "failed" for item in collection.status))

    def test_account_lookup_failure_keeps_report_explicitly_partial(self):
        with mock.patch.object(d, "_calling_account", side_effect=ValueError("Calling account metadata does not match")):
            members = self.read_archive(d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner))
        status = json.loads(members["collection-status.json"])
        self.assertEqual(status["result"], "partial")
        self.assertTrue(any(item["item"] == "calling-account" and item["status"] == "failed" for item in status["items"]))
        self.assertIn("logs/kernel-camera.txt", members)

    def test_handoff_only_for_root_sudo_export_inside_owned_account_home(self):
        home = Path(self.temp.name) / "calling-home"
        account = self.account(home=str(home))
        with mock.patch.object(d.os, "geteuid", return_value=0, create=True), \
                mock.patch.object(Path, "stat", return_value=SimpleNamespace(st_uid=1001, st_mode=stat.S_IFDIR)), \
                mock.patch.object(Path, "is_symlink", return_value=False):
            self.assertTrue(d._handoff_allowed(home / "ECM-Reports", Path("/"), account))
            self.assertFalse(d._handoff_allowed(home.parent / "elsewhere", Path("/"), account))
            self.assertFalse(d._handoff_allowed(home / "ECM-Reports", self.root, account))
            self.assertFalse(d._handoff_allowed(home / "ECM-Reports", Path("/"), {**account, "sudo": False}))
            with mock.patch.object(Path, "is_symlink", return_value=True):
                self.assertFalse(d._handoff_allowed(home / "ECM-Reports", Path("/"), account))
            with mock.patch.object(Path, "stat", return_value=SimpleNamespace(st_uid=9999, st_mode=stat.S_IFDIR)):
                self.assertFalse(d._handoff_allowed(home / "ECM-Reports", Path("/"), account))
            with mock.patch.object(d.os, "geteuid", return_value=1001, create=True):
                self.assertFalse(d._handoff_allowed(home / "ECM-Reports", Path("/"), account))

    def test_handoff_export_does_not_create_root_owned_output_directory(self):
        account = self.account()
        with mock.patch.object(d, "_calling_account", return_value=account), \
                mock.patch.object(d, "_handoff_allowed", return_value=True), \
                mock.patch.object(d, "_mkdir_private", side_effect=AssertionError("Parent must not create output")), \
                mock.patch.object(d, "_write_as_calling_account", return_value=self.out / "fixture.zip") as writer:
            result = d.export_diagnostics(self.manifest, self.snapshot, self.out, self.root, self.runner)
        self.assertEqual(result, self.out / "fixture.zip")
        self.assertFalse(self.out.exists())
        self.assertIn("summary.json", writer.call_args.args[3])
        self.assertEqual(len(self.calls), 3)

    def test_child_drops_all_privileges_before_creating_output(self):
        account = self.account()
        calls = []
        with mock.patch.object(d.os, "setgroups", side_effect=lambda value: calls.append(("groups", value)), create=True), \
                mock.patch.object(d.os, "setgid", side_effect=lambda value: calls.append(("gid", value)), create=True), \
                mock.patch.object(d.os, "setuid", side_effect=lambda value: calls.append(("uid", value)), create=True), \
                mock.patch.object(d.os, "geteuid", return_value=1001, create=True), \
                mock.patch.object(d.os, "getegid", return_value=1002, create=True), \
                mock.patch.object(d, "_no_symlink_path", side_effect=lambda *args: calls.append(("check", None))), \
                mock.patch.object(d, "_write_report_files", side_effect=lambda *args: calls.append(("write", None))):
            d._child_export(account, Path("/home/partner_person/reports"), "report.zip", {})
            self.assertEqual(calls, [("groups", []), ("gid", 1002), ("uid", 1001), ("check", None), ("write", None)])
            calls.clear()
            with mock.patch.object(d.os, "geteuid", return_value=0, create=True):
                with self.assertRaises(PermissionError):
                    d._child_export(account, Path("/home/partner_person/reports"), "report.zip", {})
            self.assertNotIn(("write", None), calls)

    @unittest.skipUnless(os.name == "posix", "POSIX descriptor guards require a POSIX host")
    def test_descriptor_reader_rejects_foreign_owner_and_nonregular_file(self):
        path = self.write("/home/fixture/operation.json", '{"operation_id":"valid"}')
        account = self.account(home=str(path.parent), uid=os.getuid())
        self.assertIn(b"valid", d._account_record(path, Path("/"), account))
        with self.assertRaises(ValueError):
            d._account_record(path, Path("/"), {**account, "uid": os.getuid() + 1})
        directory = path.parent / "directory.json"
        directory.mkdir()
        with self.assertRaises((ValueError, IsADirectoryError)):
            d._account_record(directory, Path("/"), account)
        fifo = path.parent / "pipe.json"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            d._account_record(fifo, Path("/"), account)

    @unittest.skipUnless(hasattr(os, "fork"), "Forked writer requires a POSIX host")
    def test_forked_writer_propagates_success_and_errors_without_touching_parent_identity(self):
        account = self.account(home=str(Path(self.temp.name)))
        identity = (os.geteuid(), os.getegid())
        members = {"summary.json": b'{"collection_result":"complete"}'}
        def write_fixture(_account, directory, name, content):
            return d._write_report_files(content, directory, name)
        with mock.patch.object(d, "_child_export", side_effect=write_fixture):
            archive = d._write_as_calling_account(account, self.out, "fixture.zip", members)
        self.assertEqual(self.read_archive(archive), members)
        self.assertTrue(Path(str(archive) + ".sha256").is_file())
        self.assertEqual((os.geteuid(), os.getegid()), identity)
        with mock.patch.object(d, "_child_export", side_effect=PermissionError("Fixture write denied")):
            with self.assertRaisesRegex(RuntimeError, "Fixture write denied"):
                d._write_as_calling_account(account, self.out, "denied.zip", members)
        self.assertFalse((self.out / "denied.zip").exists())


if __name__ == "__main__":
    unittest.main()
