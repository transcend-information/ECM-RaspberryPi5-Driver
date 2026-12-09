"""Numbered bilingual interface. System changes live in deploy."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from .common import message, normalize_findings, run, utc_now
from .manifest import load_manifest
from .catalog import select_target
import platform
from . import __version__
from .preferences import load_language, save_language
from .camera import preview as run_preview

# Interactive exposure is independent of installed profiles and CLI support.
# Hidden sensors remain available for explicit commands and actual-state reports.
UI_VISIBLE_SENSORS = ("gc2093", "imx675")

LABELS = {
    "version": ("工具版本", "Tool version"),
    "libcamera": ("libcamera 版本", "libcamera version"),
    "active_sensor": ("目前已綁定相機", "Currently bound camera"),
    "configured_sensor": ("下次開機相機設定", "Camera configured for next boot"),
    "reboot_pending": ("相機設定與目前不同，等待重開機", "Camera configuration differs; reboot pending"),
    "no_sensor": ("未能自動確認相機；請先選擇目標相機。", "Camera could not be identified automatically; select a target camera first."),
    "not_detected": ("尚未確認", "Not confirmed"),
    "record_access_restricted": ("管理紀錄需管理員權限；成品檢查已完成", "Management records require administrator permission; artifact checks completed"),
    "runtime_current": ("libcamera 配套已符合，無需更新。", "The libcamera stack already matches; no update is needed."),
    "runtime_unconfirmed": ("磁碟檔案相符，但目前工作階段的 libcamera 載入仍未確認；請查看檢查差異。", "Disk files match, but this session's libcamera loading is not confirmed; review the reported differences."),
    "return_menu": ("按 Enter 返回選單：", "Press Enter to return to the menu: "),
    "full_check_permission": ("完整檢查需要管理員權限，系統可能要求輸入目前使用者的密碼（輸入時不顯示字元）。此次僅檢查，不變更相機設定。", "A complete check requires administrator permission. The system may request your current user's password (characters are not shown). This check does not change camera configuration."),
    "full_check_cancelled": ("未取得完整檢查權限；可保留基本檢查結果，稍後重試。", "Full check permission was not obtained; basic inspection remains available. Retry when ready."),
    "checked": ("環境檢查已完成", "Environment check completed"),
    "photo_dir": ("照片儲存位置", "Photo location"),
    "preview_stop": ("持續預覽中；在此 Terminal 按 Ctrl+C 結束並返回選單。", "Preview continues until you press Ctrl+C in this terminal."),
    "preview_stopped": ("預覽已結束。", "Preview stopped."),
    "headless_photo": ("目前是 SSH／無桌面工作階段，將在 5 秒後拍照，不顯示預覽。", "No desktop session is available; capture will run after 5 seconds without a preview."),
    "language_saved": ("語言設定已儲存。", "Language preference saved."),
    "language_not_saved": ("此工作階段已切換語言，但偏好設定未能儲存。", "Language changed for this session; preference could not be saved."),
    "back": ("返回", "Back"),
    "camera_setup": ("相機安裝與切換", "Install or switch camera"),
    "maintenance": ("檢查與維護", "Checks and maintenance"),

    "target": ("安裝目標", "Installation target"),
    "mode": ("套件驗證模式", "Validated package mode"),
    "port": ("套件指定接頭", "Package-designated port"),
    "baseline": ("配套基準驗證", "Stack baseline validation"),
    "validated": ("指定環境已出圖；本次影像另驗證", "Capture passed on reference system; current image not verified"),
    "pending": ("待驗證", "Pending validation"),
    "unknown": ("未確認", "Unknown"),
    "system": ("裝置與系統", "Device and system"),
    "camera": ("目前相機狀態", "Current camera state"),
    "model": ("裝置", "Device"), "architecture": ("架構", "Architecture"),
    "kernel": ("核心版本", "Kernel"), "os": ("作業系統", "Operating system"),
    "module": ("載入中的 Driver 版本", "Loaded driver version"),
    "no_version": ("原成品未提供版本字串；以 srcversion／校驗辨識", "Original artifact has no version string; identified by srcversion / checksum"),
    "binding": ("目前驅動綁定", "Current driver binding"),
    "management": ("成品管理狀態", "Artifact management"),
    "boot": ("開機設定", "Boot configuration"),
    "image": ("本次影像測試", "Image test in this session"),
    "not_tested": ("尚未執行", "Not run"),
    "differences": ("需要注意的差異", "Differences requiring attention"),
    "summary": ("檢查摘要", "Check summary"),
    "warn": ("項提醒", "warnings"), "block": ("項阻擋", "blockers"),
    "warn_tag": ("提醒", "WARN"), "block_tag": ("停止", "BLOCK"),
    "info_tag": ("資訊", "INFO"),
    "no_issues": ("沒有需要注意的差異；出圖結果仍需實測。", "No attention items; capture still needs verification."),
    "scope": ("影響範圍", "Affected steps"), "detail": ("詳細資料", "Details"),
    "plan": ("本次處理計畫", "Operation plan"),
    "changes": ("預計變更檔案數", "Planned file changes"),
    "plan_only": ("僅檢查與產生計畫，未執行部署。", "Plan only; deployment has not run."),
    "start": ("1 開始執行   0 返回", "1 Start   0 Back"),
    "choose": ("請輸入選項：", "Select an option: "),
    "cancel": ("已返回，未執行部署。", "Cancelled; deployment did not run."),
    "blocked": ("此操作有阻擋項目；仍可檢查與匯出診斷。", "This operation is blocked; checks and diagnostics remain available."),
    "admin": ("安裝／還原需要管理員權限；系統可能要求密碼。", "Installation / restore requires administrator permission; sudo may request a password."),
    "linux": ("此操作需在 Raspberry Pi Linux 執行。", "Run this operation on Raspberry Pi Linux."),
    "done": ("操作結果", "Operation result"),
    "log": ("紀錄位置", "Record location"),
    "error": ("操作未完成", "Operation not completed"),
    "diag": ("診斷 ZIP", "Diagnostics ZIP"),
    "sensor_select": ("選擇目標相機", "Select target camera"),
    "unavailable": ("此相機尚未開放安裝，等待實機驗證。", "This camera is not enabled for installation; hardware validation pending."),
    "install": ("一鍵安裝／更新相機", "One-click camera installation / update"),
    "switch": ("切換已安裝相機", "Switch installed camera"),
    "runtime": ("更新影像軟體配套（libcamera）", "Update camera software stack (libcamera)"),
    "check": ("檢查環境", "Check environment"),
    "verify": ("驗證開機結果", "Verify after reboot"),
    "test": ("預覽／拍照", "Preview / capture"),
    "diagnose": ("匯出診斷資料", "Export diagnostics"),
    "restore": ("還原備份", "Restore backup"),
    "language": ("切換語言", "Change language"),
    "exit": ("離開", "Exit"),
    "invalid": ("請輸入有效選項。", "Enter a valid option."),
    "receipt": ("操作紀錄", "Operation receipt"),
    "backup": ("備份編號", "Backup ID"),
    "preview": ("持續預覽（Ctrl+C 結束）", "Continuous preview (Ctrl+C to stop)"),
    "capture": ("預覽 5 秒後拍照", "Preview for 5 seconds, then capture"),
    "test_permission": ("將開啟相機；照片僅存本機，不自動加入診斷 ZIP。", "The camera will be opened. Test images stay local and are not added to diagnostics ZIPs."),
    "desktop": ("未找到桌面顯示工作階段；可選擇拍照測試。", "No desktop display session found; a headless capture is available."),
    "busy": ("相機程式仍在執行，請先關閉後重試。", "A camera application is running; close it before retrying."),
    "app_missing": ("找不到相容的相機應用程式。", "A compatible camera application was not found."),
    "camera_missing": ("未確認所選相機的 Driver 綁定；請先驗證開機結果。", "Selected camera binding is not confirmed; verify after reboot first."),
    "test_complete": ("相機程式已結束；請另確認畫面、顏色與亮度。", "The camera application finished; image, colour and brightness need visual confirmation."),
    "no_backups": ("尚未取得本工具備份清單；可能需要管理員權限。", "No backups accessible; administrator permission may be needed."),
    "next_reboot": ("請重開；若換接模組請先正常關機斷電。下次開啟工具選「驗證開機結果」。", "Reboot; if changing the module, power off first. Then choose Verify after reboot."),
    "new_process": ("請重新啟動相機程式，再執行影像測試。", "Restart camera applications, then test capture."),
    "managed": ("本工具管理，校驗一致", "Managed by this tool; files match"),
    "drifted": ("本工具曾安裝，目前有變更", "Previously managed; files changed"),
    "matching_unmanaged": ("成品一致，安裝來源未確認", "Artifacts match; installation origin unknown"),
    "unmanaged": ("既有配套來源未確認", "Existing stack origin unknown"),
    "not_installed": ("尚未安裝／配套不完整", "Not installed / incomplete"),
    "managed_matching": ("本工具管理，校驗一致", "Managed by this tool; files match"),
    "managed_changed": ("本工具曾安裝，目前有變更", "Previously managed; files changed"),
    "content_matches_origin_unknown": ("成品一致，安裝來源未確認", "Artifacts match; installation origin unknown"),
    "receipt_unverified": ("安裝紀錄尚未核實", "Installation receipt not verified"),
    "external_or_unknown": ("既有配套來源未確認", "Existing stack origin unknown"),
    "existing_origin_unknown": ("既有配套來源未確認", "Existing stack origin unknown"),
    "partial_or_unknown": ("配套不完整或來源未確認", "Stack incomplete or origin unknown"),
    "boot_declarations": ("開機檔案中的宣告（非生效證明）", "Boot file declarations (not proof of activation)"),
    "live_sensor": ("本次開機的相機設定", "Camera configuration in the live device tree"),
    "driver": ("Driver 安裝／啟用", "Driver installation / activation"),
    "runtime_update": ("影像軟體更新", "Camera software update"),
    "overlay": ("開機設定更新", "Boot configuration update"),
    "passed": ("通過", "PASS"), "failed": ("未通過", "NOT PASSED"),
    "module_identity": ("載入中的 Driver 身分", "Loaded driver identity"),
    "runtime_identity": ("影像軟體身分與解析", "Runtime identity and resolution"),
    "live_configuration": ("本次 Device Tree 設定", "Live device tree configuration"),
    "disk_identity": ("磁碟中的 Driver／DTBO 校驗", "Driver / DTBO checksums on disk"),
    "log_failed": ("提醒：本機紀錄未能儲存；請保留畫面上的錯誤訊息。", "Warning: the local record could not be saved; keep the error shown on screen."),
    "backup_required": ("請指定有效的備份編號。", "Specify a valid backup ID."),
    "yes_required": ("非互動模式的變更操作需加上 --yes。", "Non-interactive changes require --yes."),
    "sudo_json": ("JSON 模式的變更操作請使用 sudo。", "Use sudo for changes in JSON mode."),
    "interrupted": ("操作已中斷。", "Operation interrupted."),
}


def tr(key, lang):
    return LABELS.get(key, (key, key))[0 if lang == "zh-TW" else 1]


def safe(value):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value))


def section(text):
    width = min(76, max(30, shutil.get_terminal_size((70, 24)).columns))
    print("-" * width)
    print(safe(text))
    print("-" * width)


def findings(items, lang, details=False):
    unique, summary = normalize_findings(items)
    warning, blocked = summary["warning_count"], summary["block_count"]
    print(f"{tr('summary', lang)}：{warning} {tr('warn', lang)}，{blocked} {tr('block', lang)}")
    section(tr("differences", lang))
    counts = {"W": 0, "B": 0, "I": 0}
    for item in unique:
        severity = item.get("severity")
        if severity not in ("WARN", "REPAIR", "BLOCK") and not details:
            continue
        prefix = "B" if severity == "BLOCK" else "W" if severity in ("WARN", "REPAIR") else "I"
        counts[prefix] += 1
        label = {"B": "block_tag", "W": "warn_tag", "I": "info_tag"}[prefix]
        print(f"[{tr(label, lang)} {prefix}{counts[prefix]:02}] {safe(message(item, lang))}")
        if item.get("stages") and severity == "BLOCK":
            print("  " + tr("scope", lang) + ": " + ", ".join(tr(s, lang) for s in item["stages"]))
        if details and item.get("evidence"):
            print(safe(json.dumps(item["evidence"], ensure_ascii=False, indent=2, default=str)))
    if not warning and not blocked:
        print(tr("no_issues", lang))


def render(manifest, report, lang="en", details=False):
    profile = manifest["profiles"].get(report.get("sensor"), {})
    section("Transcend | ECM For Raspberry Pi")
    print(tr("version", lang) + "：v" + __version__)
    if profile:
        print(f"{tr('target', lang)}：{profile['product']} / {profile['sensor'].upper()}")
        print(f"{tr('mode', lang)}：{profile.get('mode', tr('unknown', lang))}")
        print(f"{tr('port', lang)}：{profile.get('port', 'CSI1')} (MIPI CSI-2)")
        print(tr("baseline", lang) + "：" + tr("validated" if profile.get("hardware_validated") else "pending", lang))
    section(tr("system", lang))
    actual = report.get("actual", {})
    for key in ("model", "architecture", "kernel"):
        print(tr(key, lang) + "：" + safe(actual.get(key) or tr("unknown", lang)))
    print(tr("os", lang) + "：" + safe(str(actual.get("os_id", "")) + " " + str(actual.get("os_version", ""))))
    print(tr("libcamera", lang) + "：" + safe(actual.get("libcamera_version") or tr("unknown", lang)))
    section(tr("camera", lang))
    module = report.get("module", {})
    absent_version = "no_version" if profile.get("version_policy") == "srcversion_and_payload" and module.get("loaded_srcversion") else "unknown"
    print(tr("module", lang) + "：" + safe(module.get("loaded_version") or tr(absent_version, lang)))
    print(tr("binding", lang) + "：" + safe(module.get("bindings") or tr("unknown", lang)))
    status = report.get("management", {}).get("status", "unknown")
    print(tr("management", lang) + "：" + tr(status, lang))
    print(tr("boot_declarations", lang) + "：" + safe(report.get("boot", {}).get("overlays") or tr("unknown", lang)))
    print(tr("live_sensor", lang) + "：" + safe(report.get("boot", {}).get("live_sensor") or tr("unknown", lang)))
    state = report.get("sensor_state", {})
    print(tr("active_sensor", lang) + ": " + camera_label(manifest, state.get("active_sensor"), lang))
    print(tr("configured_sensor", lang) + ": " + camera_label(manifest, state.get("configured_sensor"), lang))
    if state.get("needs_reboot"):
        print(tr("reboot_pending", lang))
    print(tr("image", lang) + "：" + tr("not_tested", lang))
    print(tr("checked", lang))
    findings(report.get("findings", []), lang, details)
    if details:
        section(tr("detail", lang))
        print(safe(json.dumps(report, ensure_ascii=False, indent=2, default=str)))


def scan(manifest, sensor, action="check"):
    from .environment import inspect_environment
    return inspect_environment(manifest, sensor=sensor, action=action)


def save_log(report, lang="en"):
    from .diagnostics import save_operation
    base = Path("/var/lib/transcend-ecm/logs") if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0 else Path.home() / ".local/state/transcend-ecm/logs"
    try:
        return save_operation(report, base)
    except (OSError, ValueError):
        print(tr("log_failed", lang), file=sys.stderr)
        return None


def elevate(args, bundle):
    forwarded = [args.command, "--sensor", args.sensor, "--lang", args.lang]
    if args.yes or args.command != "restore" or args.backup:
        forwarded.append("--yes")
    if getattr(args, 'runtime_choice', 'auto') != 'auto':
        forwarded += ['--runtime-choice', args.runtime_choice]
    if getattr(args, 'target_kernel', None):
        forwarded += ['--target-kernel', args.target_kernel]
    if getattr(args, 'reviewed_plan', None):
        forwarded += ['--reviewed-plan', args.reviewed_plan]
    if args.backup:
        forwarded += ["--backup", args.backup]
    if args.json:
        forwarded.append("--json")
    if args.details:
        forwarded.append("--details")
    return subprocess.run(["sudo", "--", sys.executable, "-B", str(bundle / "launcher.py"), *forwarded], check=False).returncode


def print_result(result, lang):
    section(tr("done", lang))
    status = result.get("status", "unknown")
    translated = {"installed": ("檔案已部署", "Files deployed"),
                  "deployed_pending_reboot": ("檔案已部署，等待重開", "Files deployed; reboot pending"),
                  "switched_pending_reboot": ("設定已切換，等待重開", "Configuration changed; reboot pending"),
                  "runtime_updated": ("影像軟體配套已更新", "Camera software stack updated"),
                  "verified_unchanged": ("檔案已符合，沿用現有配套", "Files match; existing stack retained"),
                  "restored_pending_reboot": ("備份已還原，等待重開", "Backup restored; reboot pending"),
                  "pending_reboot": ("檔案已部署，等待重開", "Files deployed; reboot pending"),
                  "restored": ("備份已還原", "Backup restored"),
                  "unchanged": ("配套已符合，沿用現有檔案", "Stack matches; existing files retained"),
                  "completed": ("此階段已完成", "This stage completed")}
    print(translated.get(status, (safe(status), safe(status)))[0 if lang == "zh-TW" else 1])
    for key, label in (("operation_id", "receipt"), ("backup_id", "backup")):
        if result.get(key):
            print(tr(label, lang) + ": " + safe(result[key]))
    print(tr("next_reboot" if result.get("needs_reboot") or result.get("pending_reboot") else "new_process", lang))


def mutate(args, bundle, manifest):
    from .deploy import make_plan, apply_plan, restore, update_state
    if not sys.platform.startswith("linux"):
        raise RuntimeError(tr("linux", args.lang))
    if args.command == "restore":
        if not args.backup and not args.yes and sys.stdin.isatty():
            if os.geteuid() != 0:
                print(tr("admin", args.lang))
                return elevate(args, bundle)
            directory = Path("/var/backups/ecm-terminal")
            backups = sorted(p.name for p in directory.iterdir()
                             if p.is_dir() and not p.is_symlink() and (p / "manifest.json").is_file()) if directory.exists() else []
            if not backups:
                print(tr("no_backups", args.lang))
                return 0
            for index, backup in enumerate(backups, 1):
                print(f"{index} {backup}")
            pick = input(tr("choose", args.lang)).strip()
            if not pick.isdigit() or len(pick) > 6 or not 1 <= int(pick) <= len(backups):
                args.restore_cancelled = True
                return 0
            args.backup = backups[int(pick) - 1]
        if not args.backup or not re.fullmatch(r"[A-Za-z0-9._+-]+", args.backup):
            raise ValueError(tr("backup_required", args.lang))
        plan = {"action": "restore", "backup_id": args.backup}
    else:
        action = {"update-runtime": "runtime"}.get(args.command, args.command)
        report = scan(manifest, args.sensor, action)
        plan = make_plan(bundle, manifest, args.sensor, action, report)
        if getattr(args, 'reviewed_plan', None) and plan['fingerprint'] != args.reviewed_plan:
            raise RuntimeError('The reviewed plan has changed. Review a fresh plan before writing.')
        if not args.json:
            render(manifest, report, args.lang)
            section(tr("plan", args.lang))
            findings(plan.get("findings", []), args.lang)
            print(tr("changes", args.lang) + ": " + str(len(plan.get("entries", []))))
        if plan.get("blocked"):
            plan_findings, plan_summary = normalize_findings(plan.get("findings", []))
            save_log({**report, "action": action, "result": "blocked", "findings": plan_findings,
                      "selection": getattr(args, 'runtime_decision', report.get('selection')),
                      "summary": {**report.get("summary", {}), **plan_summary}}, args.lang)
            if args.json:
                print(json.dumps(plan, ensure_ascii=False, indent=2, default=str))
            else:
                print(tr("blocked", args.lang))
            return 2
        if args.command == "update-runtime" and not plan.get("entries") and update_state.observe().get("status") != "incomplete":
            from .deploy import _runtime_check
            try:
                _runtime_check(manifest, report, Path("/"), run)
                actual = report.get("actual", {})
                if (not actual.get("runtime_resolution_matches") or not actual.get("app_abi_matches")
                        or actual.get("runtime_override_names")):
                    raise RuntimeError(tr("runtime_unconfirmed", args.lang))
            except (OSError, ValueError, RuntimeError) as exc:
                save_log({**report, "action": "runtime", "result": "failed",
                          "error": str(exc)}, args.lang)
                raise
            result = {"status": "verified_unchanged", "action": "runtime", "needs_reboot": False}
            path = save_log({**report, "action": "runtime", "result": "verified_unchanged"}, args.lang)
            if args.json:
                print(json.dumps(result))
            else:
                print(tr("runtime_current", args.lang))
                if path:
                    print(tr("log", args.lang) + ": " + str(path))
            return 0
    if not args.yes:
        if not sys.stdin.isatty():
            raise RuntimeError(tr("yes_required", args.lang))
        print(tr("start", args.lang))
        if input(tr("choose", args.lang)).strip() != "1":
            if args.command == "restore":
                args.restore_cancelled = True
            print(tr("cancel", args.lang))
            return 0
    if os.geteuid() != 0:
        if args.json:
            raise PermissionError(tr("sudo_json", args.lang))
        print(tr("admin", args.lang))
        return elevate(args, bundle)
    try:
        result = restore(args.backup) if args.command == "restore" else apply_plan(bundle, manifest, plan)
    except (OSError, ValueError, RuntimeError) as exc:
        failure = {"timestamp": utc_now(), "action": args.command, "sensor": args.sensor,
                   "release_id": manifest["release_id"], "result": "failed", "error": str(exc)}
        if args.command != "restore":
            failure.update(actual=report.get("actual", {}), findings=plan.get("findings", []))
        failure['selection'] = getattr(args, 'runtime_decision', None)
        path = save_log(failure, args.lang)
        if path and not args.json:
            print(tr("log", args.lang) + ": " + str(path))
        raise
    if hasattr(args, 'runtime_decision'):
        result['runtime_decision'] = args.runtime_decision
        save_log({'action': args.command, 'sensor': args.sensor, 'operation_id': result.get('operation_id'),
                  'result': result['status'], 'selection': args.runtime_decision, 'backup_id': result.get('backup_id')}, args.lang)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print_result(result, args.lang)
    return 0


def verification_choice(catalog, kernel, sensor, rows, root=Path('/')):
    """Match the live module and an installed stack. Never use Install ranking."""
    from .common import read_text
    if sensor not in ('gc2093','imx675'):
        return None
    module = root / 'sys/module' / sensor
    identity = (read_text(module/'version'), read_text(module/'srcversion'))
    eligible = [r for r in rows if r.get('ready') is True and r.get('installed') is True]
    for row in eligible:
        profile = select_target(catalog,kernel,row['id'])['profiles'][sensor]
        if (profile.get('kernel') == kernel and identity[1] and
                identity == (profile.get('module_version') or '', profile.get('module_srcversion'))):
            return row
    # Keep the ordinary detailed failure report for an absent/unknown module.
    # verify() scans again, independently checking loaded, disk, binding and boot.
    return next(iter(eligible), None)


def verify(manifest, sensor):
    return verification_report(manifest, sensor, scan(manifest, sensor, "verify"))


def verification_report(manifest, sensor, report):
    p = manifest["profiles"][sensor]
    m, boot = report.get("module", {}), report.get("boot", {})
    actual = report.get("actual", {})
    version_ok = (not p.get("module_version") and not m.get("loaded_version")
                  if p.get("version_policy") == "srcversion_and_payload" else
                  bool(p.get("module_version") and m.get("loaded_version") == p["module_version"]))
    checks = {"module_identity": bool(p.get("available") and version_ok and
                                      p.get("module_srcversion") and m.get("loaded_identity_matches") and
                                      m.get("loaded_srcversion") == p["module_srcversion"]),
              "disk_identity": bool(m.get("disk_payload_matches")),
              "binding": bool(m.get("bindings")),
              "live_configuration": bool(boot.get("target_live_matches")),
              "runtime_identity": bool(actual.get("runtime_payload_matches") and
                                       actual.get("runtime_resolution_matches") and actual.get("app_abi_matches") and
                                       not actual.get("runtime_override_names"))}
    activation_pending = report.get("sensor_state", {}).get("needs_reboot") is True
    report["verification"] = {"choice": manifest.get("selection", {}).get("choice"), "checks": checks, "passed": all(checks.values()) and not activation_pending,
                              "activation_pending": activation_pending,
                              "image_test": "not_run", "timestamp": utc_now()}
    return report


def camera_test(args, manifest):
    if not sys.platform.startswith("linux"):
        raise RuntimeError(tr("linux", args.lang))
    report = scan(manifest, args.sensor, "test")
    if report.get("busy"):
        raise RuntimeError(tr("busy", args.lang))
    if not report.get("module", {}).get("bindings"):
        raise RuntimeError(tr("camera_missing", args.lang))
    if args.kind == "preview" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise RuntimeError(tr("desktop", args.lang))
    from .camera_apps import reported_applications
    app = reported_applications(report)["hello" if args.kind == "preview" else "still"]
    if not app:
        raise RuntimeError(tr("app_missing", args.lang))
    if not args.yes:
        print(tr("test_permission", args.lang))
        print(tr("start", args.lang))
        if not sys.stdin.isatty() or input(tr("choose", args.lang)).strip() != "1":
            return 0
    output_dir = args.output or Path.home() / "Pictures/ECM"
    if args.kind == "capture":
        output_dir.mkdir(parents=True, exist_ok=True)
    import uuid
    op = time.strftime("capture-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    photo = None
    if args.kind == "capture":
        from .ecm300_preview import prepare
        prepare(app)
        descriptor, name = tempfile.mkstemp(prefix=op + "-", suffix=".jpg", dir=str(output_dir))
        os.close(descriptor)
        photo = Path(name)
    argv = [app, "-t", "0"] if args.kind == "preview" else [app, "-t", "5000", "-o", str(photo)]
    if args.kind == "capture" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        argv.append("-n")
        if not args.json:
            print(tr("headless_photo", args.lang))
    if args.kind == "preview":
        if not args.json:
            print(tr("preview_stop", args.lang), flush=True)
        from .mode_preview import LivePreview, measure
        live = LivePreview(None, lambda _line: None)
        result = run_preview([*argv, '--verbose', '2'], on_line=live.observe, ready=live.ready)
        evidence = measure(result, None)
        got_frame = (evidence['received_frames'] > 0 if evidence['count_from_summary'] else live.ready.is_set())
        result['first_frame_seen'] = evidence['window_observed'] and got_frame
        if result['timed_out']:
            result['stderr'] += '\nTimed out waiting for the first frame and preview window. Retry preview.'

    else:
        result = run(argv, timeout=40)
    valid_photo = False
    if photo is not None and photo.is_file() and not photo.is_symlink() and photo.stat().st_size > 4:
        with photo.open("rb") as stream:
            first = stream.read(2)
            stream.seek(-2, 2)
            valid_photo = first == b"\xff\xd8" and stream.read(2) == b"\xff\xd9"
    success = (result["returncode"] == 0 or (args.kind == "preview" and result.get("user_stopped"))) and (args.kind == "preview" or valid_photo)
    if args.kind == "preview":
        success = success and result["first_frame_seen"] and not result["timed_out"]
    tested = {**report, "action": "test", "operation_id": op,
              "result": ("capture_file_created" if args.kind == "capture" else "application_completed") if success else "failed",
              "test_result": {**result, "kind": args.kind,
                              "capture_file_valid": valid_photo if photo else None,
                              "human_confirmation": "pending"}}
    path = save_log(tested, args.lang)
    if args.json:
        print(json.dumps(tested, ensure_ascii=False, indent=2))
    else:
        print(tr("preview_stopped" if result.get("user_stopped") else "test_complete", args.lang) if success else tr("error", args.lang))
        if not success:
            print(safe(result.get("stderr", "")[-1500:]))
        if photo and valid_photo:
            print(tr("photo_dir", args.lang) + ": " + str(photo))
        if path:
            print(tr("log", args.lang) + ": " + str(path))
    return 0 if success else 2


def parser():
    p = argparse.ArgumentParser(description="Transcend ECM For Raspberry Pi / 相機安裝工具")
    p.add_argument("command", nargs="?", default="menu", choices=("menu", "check", "status", "verify", "plan", "install", "switch", "update-runtime", "diagnose", "restore", "test"))
    p.add_argument("--lang", choices=("zh-TW", "en"), default=None)
    p.add_argument("--sensor", choices=("auto", "gc2093", "imx675"), default="auto")
    p.add_argument("--json", action="store_true")
    p.add_argument("--details", action="store_true")
    p.add_argument("--runtime-choice", default="auto", help="Automatic or a runtime ID from the package catalog")
    p.add_argument("--target-kernel", help="Full kernel ABI of the catalog package to prepare or deploy")
    p.add_argument("--reviewed-plan", help=argparse.SUPPRESS)
    p.add_argument("--yes", action="store_true")
    p.add_argument("--backup")
    p.add_argument("--output", type=Path)
    p.add_argument("--action", choices=("install", "switch", "runtime"), default="install")
    p.add_argument("--kind", choices=("preview", "capture"), default="preview")
    return p


def select_sensor(manifest, lang):
    choices = {str(index): name for index, name in enumerate(UI_VISIBLE_SENSORS, 1)
               if name in manifest["profiles"]}
    while True:
        section(tr("sensor_select", lang))
        for index, name in choices.items():
            profile = manifest["profiles"][name]
            suffix = "" if profile.get("available") else " - " + tr("pending", lang)
            print(f"{index} {profile['product']} / {name.upper()}{suffix}")
        print("0 " + tr("back", lang))
        value = input(tr("choose", lang)).strip()
        if value == "0":
            return None
        if value not in choices:
            print(tr("invalid", lang))
            continue
        selected = choices[value]
        if not manifest["profiles"][selected].get("available"):
            print(tr("unavailable", lang))
            return None
        return selected


def camera_label(manifest, name, lang):
    profile = manifest["profiles"].get(name)
    return (profile["product"] + " / " + name.upper()) if profile else tr("not_detected", lang)


def dashboard(manifest, report, lang):
    section("Transcend | ECM For Raspberry Pi")
    print(tr("version", lang) + ": v" + __version__)
    actual = report.get("actual", {})
    state = report.get("sensor_state", {})
    for key in ("model", "kernel"):
        print(tr(key, lang) + ": " + safe(actual.get(key) or tr("unknown", lang)))
    print(tr("libcamera", lang) + ": " + safe(actual.get("libcamera_version") or tr("unknown", lang)))
    print(tr("active_sensor", lang) + ": " + camera_label(manifest, state.get("active_sensor"), lang))
    print(tr("configured_sensor", lang) + ": " + camera_label(manifest, state.get("configured_sensor"), lang))
    if state.get("needs_reboot"):
        print(tr("reboot_pending", lang))
    print(tr("image", lang) + ": " + tr("not_tested", lang))
    summary = report.get("summary", {})
    print(tr("summary", lang) + ": " + str(summary.get("warning_count", 0)) + " " +
          tr("warn", lang) + ", " + str(summary.get("block_count", 0)) + " " + tr("block", lang))


def choose_language(args):
    section(tr("language", args.lang))
    print("1  繁體中文")
    print("2  English")
    print("0  " + tr("back", args.lang))
    choice = input(tr("choose", args.lang)).strip()
    if choice not in ("1", "2"):
        return
    args.lang = "zh-TW" if choice == "1" else "en"
    try:
        save_language(args.lang)
        print(tr("language_saved", args.lang))
    except (OSError, ValueError):
        print(tr("language_not_saved", args.lang))


def menu(args, bundle, manifest):
    if not sys.stdin.isatty():
        parser().print_help()
        return 0
    groups = {
        "1": ("camera_setup", {"1": ("install", "install"), "2": ("switch", "switch")}),
        "2": ("test", {"1": ("preview", "preview"), "2": ("capture", "capture")}),
        "3": ("maintenance", {"1": ("check", "check"), "2": ("verify", "verify"),
                              "3": ("update-runtime", "runtime"), "4": ("diagnose", "diagnose")}),
    }
    report = scan(manifest, "auto")
    while True:
        dashboard(manifest, report, args.lang)
        section(tr("choose", args.lang))
        for index, (label, _) in groups.items():
            print(f"{index}  {tr(label, args.lang)}")
        print("9  " + tr("language", args.lang))
        print("0  " + tr("exit", args.lang))
        choice = input(tr("choose", args.lang)).strip()
        if choice == "0":
            return 0
        if choice == "9":
            choose_language(args)
            continue
        if choice not in groups:
            print(tr("invalid", args.lang))
            continue
        label, options = groups[choice]
        section(tr(label, args.lang))
        for index, (_, label) in options.items():
            print(f"{index}  {tr(label, args.lang)}")
        print("0  " + tr("back", args.lang))
        selection = input(tr("choose", args.lang)).strip()
        if selection == "0":
            continue
        if selection not in options:
            print(tr("invalid", args.lang))
            continue
        command = options[selection][0]
        copied = argparse.Namespace(**vars(args))
        copied.command, copied.sensor = command, "auto"
        if command in ("install", "switch"):
            selected = select_sensor(manifest, args.lang)
            if not selected:
                continue
            copied.sensor = selected
        if command in ("preview", "capture"):
            copied.command, copied.kind = "test", command
            copied.yes = True
        try:
            execute(copied, bundle, manifest)
        except (OSError, ValueError, RuntimeError) as exc:
            print(tr("error", args.lang) + ": " + safe(exc))
        except KeyboardInterrupt:
            print(tr("interrupted", args.lang))
        input(tr("return_menu", args.lang))
        report = scan(manifest, "auto")


def execute(args, bundle, manifest):
    if args.command == "menu":
        return menu(args, bundle, manifest)
    if args.sensor == "auto" and args.command not in ("check", "status", "diagnose", "restore"):
        from .environment import detect_sensor_state
        state = detect_sensor_state(manifest)
        selected = state.get("selected_sensor")
        if args.command in ("install", "switch", "plan") or not selected:
            if sys.stdin.isatty() and not args.json:
                selected = select_sensor(manifest, args.lang)
            else:
                raise ValueError(tr("no_sensor", args.lang) + " --sensor gc2093 / --sensor imx675")
        if not selected:
            return 0
        args.sensor = selected
    if args.command in ("install", "switch", "update-runtime", "restore"):
        return mutate(args, bundle, manifest)
    if args.command == "test":
        return camera_test(args, manifest)
    report = verify(manifest, args.sensor) if args.command == "verify" else scan(manifest, args.sensor, args.action if args.command == "plan" else args.command)
    if (args.command in ("check", "verify") and
            report.get("management", {}).get("status") == "record_access_restricted" and
            sys.platform.startswith("linux") and os.geteuid() != 0 and
            sys.stdin.isatty() and not args.json):
        print(tr("full_check_permission", args.lang), flush=True)
        try:
            result = elevate(args, bundle)
        except KeyboardInterrupt:
            print(tr("full_check_cancelled", args.lang))
            return 130
        return result
    log = save_log(report, args.lang)
    if args.command == "diagnose":
        from .diagnostics import export_diagnostics
        path = export_diagnostics(manifest, report, args.output or Path.home() / "ECM-Reports")
        print(json.dumps({"diagnostics": str(path)}, ensure_ascii=False) if args.json else tr("diag", args.lang) + ": " + str(path))
        return 0
    if args.command == "plan":
        from .deploy import make_plan
        result = make_plan(bundle, manifest, args.sensor, args.action, report)
        if hasattr(args, 'runtime_decision'):
            result['runtime_decision'] = args.runtime_decision
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        else:
            render(manifest, report, args.lang, args.details)
            section(tr("plan", args.lang))
            findings(result.get("findings", []), args.lang, args.details)
            print(tr("changes", args.lang) + ": " + str(len(result.get("entries", []))))
            print(tr("plan_only", args.lang))
        return 2 if result.get("blocked") else 0
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        render(manifest, report, args.lang, args.details)
        if args.command == "verify":
            section(tr("verify", args.lang))
            for key, value in report["verification"]["checks"].items():
                print(tr(key, args.lang) + ": " + tr("passed" if value else "failed", args.lang))
        if log:
            print(tr("log", args.lang) + ": " + str(log))
    return 2 if args.command == "verify" and not report["verification"]["passed"] else 0


def main(argv=None):
    args = parser().parse_args(argv)
    args.lang = args.lang or load_language()
    bundle = Path(__file__).resolve().parents[1]
    try:
        catalog = load_manifest(bundle, verify=False)
        manifest = select_target(catalog, platform.release())
        if catalog.get('manager'):
            from . import manager
            if args.target_kernel and args.command not in ('plan', 'install', 'switch', 'update-runtime'):
                raise ValueError('--target-kernel applies only to a deployment plan or action')
            if args.command == 'menu':
                return manager.home(args, bundle, catalog)
            if args.command != 'restore':
                state = None
                if args.sensor == 'auto':
                    from .environment import detect_sensor_state
                    state = detect_sensor_state(manifest)
                sensor = args.sensor if state is None else state.get('selected_sensor')
                installing = args.command in ('install', 'switch', 'plan', 'update-runtime')
                if installing and args.sensor == 'auto':
                    if not sys.stdin.isatty() or args.json:
                        raise ValueError('Select --sensor gc2093 or imx675')
                    sensor = select_sensor(manifest, args.lang)
                    if not sensor:
                        return 0
                if sensor:
                    args.sensor = sensor
                fixed_install = args.command == 'install' or (args.command == 'plan' and args.action == 'install')
                rows = manager.options(bundle, catalog, sensor, installed_only=not installing) if sensor and not fixed_install else []
                if fixed_install:
                    from .install_target import target
                    from .catalog import package_view
                    if not args.target_kernel:
                        raise ValueError('Install requires --target-kernel. Select the full kernel release.')
                    picked = target(sensor, args.target_kernel)
                    if args.runtime_choice not in ('auto', picked['id']):
                        raise ValueError('This environment has a fixed runtime: ' + picked['id'])
                elif installing:
                    from . import target_packages
                    from .catalog import package_view
                    kernel = args.target_kernel or platform.release()
                    packages = target_packages.choices(catalog, sensor, platform.release(), rows)
                    if args.runtime_choice == 'auto':
                        picked = target_packages.recommendation(packages, kernel)
                    else:
                        picked = next((r for r in packages if r['kernel'] == kernel and r['id'] == args.runtime_choice), None)
                elif args.command == 'verify' and args.runtime_choice == 'auto':
                    picked = verification_choice(catalog,platform.release(),sensor,rows)
                else:
                    picked = manager.choose(rows, args.runtime_choice)
                args.runtime_decision = {'policy': 'selected-environment' if fixed_install else args.runtime_choice, 'candidates': rows,
                                         'selected': picked['id'] if picked else None}
                if picked:
                    manifest = (package_view(catalog, picked['kernel'], picked['id'], sensor) if installing else
                                select_target(catalog, platform.release(), picked['id'], sensor=sensor))
                    if installing:
                        args.target_kernel = picked['kernel']
                        args.runtime_decision['target'] = picked
                    args.runtime_choice = picked['id']
                elif installing or args.command in ('verify', 'test'):
                    issue = {'result': 'unavailable', 'blocked': True, 'sensor': sensor, 'action': args.command,
                             'selection': {'policy': args.runtime_choice, 'candidates': rows, 'selected': None},
                             'error': 'Requested runtime is unavailable; files retained'}
                    import uuid
                    issue['operation_id'] = uuid.uuid4().hex
                    report_path = save_log(issue, args.lang)
                    issue['report_path'] = str(report_path) if report_path else None
                    print(json.dumps(issue, ensure_ascii=False))
                    return 2
        return execute(args, bundle, manifest)
    except KeyboardInterrupt:
        print(tr("error", args.lang) + ": " + tr("interrupted", args.lang), file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        error = {"error": type(exc).__name__, "detail": str(exc)}
        print(json.dumps(error, ensure_ascii=False) if args.json else tr("error", args.lang) + ": " + safe(exc), file=sys.stderr)
        return 2
