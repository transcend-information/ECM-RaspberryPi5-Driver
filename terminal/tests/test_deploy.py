"""Isolated fake-command deployment tests; never touch the host camera stack."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

from ecm import common, deploy, manifest as manifests


KERNEL = '6.12.25+rpt-rpi-2712'
MODULE = '/lib/modules/' + KERNEL + '/updates/transcend/gc2093.ko.xz'
OVERLAY = '/boot/firmware/overlays/gc2093_transcend.dtbo'
LIBRARY = '/usr/local/lib/aarch64-linux-gnu/libcamera.so.0.5.2'


def fdt(frequency=660000000):
    strings = b'link-frequencies\0'
    tree = struct.pack('>I', 1) + b'\0\0\0\0'
    tree += struct.pack('>IIIQ', 3, 8, 0, frequency)
    tree += struct.pack('>II', 2, 9)
    reserve = b'\0' * 16
    start = 40 + len(reserve)
    header = struct.pack('>10I', 0xd00dfeed, start + len(tree) + len(strings), start,
                         start + len(tree), 40, 17, 16, 0, len(strings), len(tree))
    return header + reserve + tree + strings


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ecm-deploy-fixture-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.bundle = self.base / 'bundle'
        self.root = self.base / 'fixture'
        self.bundle.mkdir()
        self.root.mkdir()
        self.calls = []
        self.fail_once = None
        self.rules = ''
        self.resolve_wrong = False
        self.entry_module = self.payload('payload/gc2093.ko.xz', MODULE, b'fake-module')
        self.entry_dtbo = self.payload('payload/gc2093.dtbo', OVERLAY, fdt())
        self.entry_lib = self.payload('payload/libcamera.so.0.5.2', LIBRARY, b'fake-runtime')
        runtime_entries = [self.entry_lib]
        runtime_targets = [
            '/usr/local/lib/aarch64-linux-gnu/' + name for name in
            ('libcamera.so', 'libcamera.so.0.5', 'libcamera-base.so', 'libcamera-base.so.0.5', 'libcamera-base.so.0.5.2')]
        runtime_targets += ['/usr/local/lib/aarch64-linux-gnu/libcamera/ipa/ipa_rpi_pisp.so',
                            '/usr/local/lib/aarch64-linux-gnu/libcamera/ipa/ipa_rpi_pisp.so.sign',
                            '/usr/local/libexec/libcamera/raspberrypi_ipa_proxy',
                            '/usr/local/share/libcamera/ipa/rpi/pisp/gc2093.json']
        for index, target in enumerate(runtime_targets):
            runtime_entries.append(self.payload('payload/runtime-' + str(index), target, ('runtime-' + str(index)).encode()))
        self.manifest = {
            'schema_version': 1, 'release_id': 'ecm-test.1', 'release_status': 'engineering_candidate',
            'baseline': {'model_prefix': 'Raspberry Pi 5', 'architecture': 'aarch64', 'kernel': KERNEL},
            'profiles': {
                'gc2093': {'sensor': 'gc2093', 'product': 'ECM100', 'available': True,
                           'hardware_validated': True, 'terminal_validated': False,
                           'kernel': KERNEL, 'architecture': 'aarch64', 'module_name': 'gc2093',
                           'overlay_name': 'gc2093_transcend', 'module_version': 'validated.1',
                           'module_srcversion': 'ABCDEF', 'link_frequency_hz': 660000000,
                           'lanes': 2, 'files': [self.entry_module, self.entry_dtbo]},
                'imx675': {'sensor': 'imx675', 'product': 'ECM300', 'available': False, 'files': []}},
            'runtime': {'available': True, 'stack_id': 'tested-stack.1', 'supported_profiles': ['gc2093'],
                        'app_soname': 'libcamera.so.0.5', 'files': runtime_entries}}
        self.save_manifest()
        self.write('/boot/firmware/config.txt', b'[all]\ncamera_auto_detect=1\ndtoverlay=gc2093-396-test\n')
        self.write('/usr/bin/libcamera-hello', b'fake-camera-app')
        self.snapshot = {'actual': {'model': 'Raspberry Pi 5 Model B Rev 1.1', 'architecture': 'aarch64',
                                    'kernel': KERNEL, 'app': '/usr/bin/libcamera-hello'},
                         'module': {'loaded_version': '396-integrated.1'},
                         'boot': {'live_sensor': ['gc2093'], 'live_frequency_hz': [396000000]},
                         'findings': [], 'busy': []}
        self.inspector = mock.patch.object(deploy, '_inspect', side_effect=lambda *a, **k: copy.deepcopy(self.snapshot))
        self.inspector.start()
        self.addCleanup(self.inspector.stop)

    def payload(self, name, target, content):
        path = self.bundle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return {'source': name, 'target': target, 'sha256': hashlib.sha256(content).hexdigest(), 'mode': 0o644}

    def save_manifest(self):
        (self.bundle / 'manifest.json').write_text(json.dumps(self.manifest))

    def write(self, target, data):
        path = common.mapped(self.root, target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def populate(self):
        for item in manifests.all_entries(self.manifest, 'gc2093'):
            self.write(item['target'], (self.bundle / item['source']).read_bytes())
        override = deploy._override(self.manifest['profiles']['gc2093'])
        self.write(override['target'], override['content'].encode())

    def plan(self, action='install', sensor='gc2093'):
        return deploy.make_plan(self.bundle, self.manifest, sensor, action, self.snapshot, self.root)

    def runner(self, args, **kwargs):
        args = [str(x) for x in args]
        self.calls.append((args, kwargs))
        command = Path(args[0]).name
        result = {'returncode': 0, 'stdout': '', 'stderr': '', 'missing': False, 'timed_out': False}
        if self.fail_once == command:
            self.fail_once = None
            return dict(result, returncode=1, stderr='injected failure')
        if command == 'modinfo':
            if '-F' in args:
                result['stdout'] = {'name': 'gc2093', 'vermagic': KERNEL + ' SMP', 'version': 'validated.1', 'srcversion': 'ABCDEF'}[args[2]]
            else:
                result['stdout'] = '/other/gc2093.ko.xz' if self.resolve_wrong else str(common.mapped(self.root, MODULE))
        elif command == 'modprobe':
            result['stdout'] = self.rules if '-c' in args else 'insmod ' + str(common.mapped(self.root, MODULE))
        elif command == 'ldd':
            self.assertFalse(str(args[-1]).endswith('.sign'), 'Opaque IPA signature must never be passed to ldd')
            env = kwargs.get('env', {})
            libdir = Path(env.get('LD_LIBRARY_PATH', str(common.mapped(self.root, '/usr/local/lib/aarch64-linux-gnu'))))
            result['stdout'] = ('libcamera.so.0.5 => ' + str(libdir / 'libcamera.so.0.5') + ' (0x1)\n' +
                                'libcamera-base.so.0.5 => ' + str(libdir / 'libcamera-base.so.0.5') + ' (0x2)\n' +
                                'libc.so.6 => /lib/libc.so.6 (0x3)')
        elif command in {'libcamera-hello', 'rpicam-hello'}:
            self.assertEqual(args[-1], '--version')
            result['stdout'] = 'libcamera v0.5.2'
        elif command == 'uname':
            result['stdout'] = KERNEL if args[-1] == '-r' else 'aarch64'
        elif command == 'lsinitramfs':
            result['stdout'] = 'usr/lib/modules/' + KERNEL + '/kernel/drivers/media/i2c/gc2093.ko.xz'
        elif command not in {'depmod', 'ldconfig', 'ps'}:
            raise AssertionError('Unexpected external command: ' + str(args))
        return result

    def apply(self, plan=None):
        return deploy.apply_plan(self.bundle, self.manifest, plan or self.plan(), self.root, runner=self.runner)

    def test_plan_is_read_only_and_covers_full_install(self):
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        plan = self.plan()
        self.assertFalse(plan['blocked'])
        self.assertEqual({x['component'] for x in plan['entries']}, {'driver', 'runtime', 'boot', 'module-index'})
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertFalse(common.mapped(self.root, '/var/lib/transcend-ecm').exists())

    def test_exact_kernel_override_escapes_regex_and_anchors(self):
        text = deploy._override(self.manifest['profiles']['gc2093'])['content']
        regex = text.splitlines()[1].split()[2]
        self.assertIsNotNone(__import__('re').fullmatch(regex, KERNEL))
        self.assertIsNone(__import__('re').fullmatch(regex, '6x12x25+rpt-rpi-2712'))
        self.assertIsNone(__import__('re').search(regex, 'prefix' + KERNEL))

    def test_install_transaction_and_receipt(self):
        receipt = self.apply()
        self.assertEqual(receipt['status'], 'deployed_pending_reboot')
        self.assertTrue(receipt['backup_id'])
        self.assertEqual(common.mapped(self.root, MODULE).read_bytes(), b'fake-module')
        self.assertIn('dtoverlay=gc2093_transcend', common.read_text(common.mapped(self.root, '/boot/firmware/config.txt')))
        self.assertEqual(json.loads(common.mapped(self.root, deploy.STATE).read_text())['operation_id'], receipt['operation_id'])
        self.assertTrue(any(c[0][0] == 'depmod' for c in self.calls))
        self.assertFalse(any(c[0][0] in {'reboot', 'insmod', 'rmmod', 'apt', 'dpkg', 'kill'} for c in self.calls))

    def test_runtime_only_never_changes_module_or_boot(self):
        before_boot = common.mapped(self.root, '/boot/firmware/config.txt').read_bytes()
        self.write(MODULE, b'unrelated-installed-driver')
        self.snapshot['actual']['kernel'] = 'different-kernel'
        self.snapshot['module'] = {'loaded_version': 'validated.1', 'loaded_srcversion': 'ABCDEF'}
        plan = self.plan('runtime')
        self.assertFalse(plan['blocked'])
        self.assertEqual({x['component'] for x in plan['entries']}, {'runtime'})
        receipt = self.apply(plan)
        self.assertEqual(receipt['status'], 'runtime_updated')
        self.assertEqual(common.mapped(self.root, MODULE).read_bytes(), b'unrelated-installed-driver')
        self.assertEqual(common.mapped(self.root, '/boot/firmware/config.txt').read_bytes(), before_boot)
        self.assertFalse(any(c[0][0] in {'depmod', 'modinfo', 'modprobe'} for c in self.calls))

    def test_switch_requires_complete_stack_and_changes_boot_only(self):
        self.assertTrue(self.plan('switch')['blocked'])
        self.populate()
        plan = self.plan('switch')
        self.assertFalse(plan['blocked'])
        self.assertEqual({x['component'] for x in plan['entries']}, {'boot'})
        self.apply(plan)
        self.assertFalse(any(c[0][0] in {'depmod', 'ldconfig'} for c in self.calls))

    def test_kernel_mismatch_blocks_install_but_runtime_is_independent(self):
        self.snapshot['actual']['kernel'] = 'other-kernel'
        self.assertTrue(self.plan()['blocked'])
        self.snapshot['module'] = {'loaded_version': 'validated.1', 'loaded_srcversion': 'ABCDEF'}
        self.assertFalse(self.plan('runtime')['blocked'])

    def test_runtime_architecture_mismatch_is_blocked_from_check_snapshot(self):
        self.snapshot['actual']['architecture'] = 'x86_64'
        self.assertTrue(self.plan('runtime')['blocked'])

    def test_unknown_overlay_conflict_does_not_block_independent_runtime(self):
        self.write('/boot/firmware/config.txt', b'dtoverlay=gc2093-mystery\n')
        self.assertTrue(self.plan()['blocked'])
        self.snapshot['module'] = {'loaded_version': 'validated.1', 'loaded_srcversion': 'ABCDEF'}
        self.assertFalse(self.plan('runtime')['blocked'])

    def test_runtime_only_does_not_mix_with_396_driver(self):
        plan = self.plan('runtime')
        self.assertTrue(plan['blocked'])
        self.assertIn('RUNTIME_DRIVER_COMPATIBILITY', [x['code'] for x in plan['findings']])

    def test_legacy_module_without_version_requires_explicit_policy(self):
        profile = copy.deepcopy(self.manifest['profiles']['gc2093'])
        profile['module_version'] = None
        with self.assertRaisesRegex(RuntimeError, 'explicit srcversion_and_payload policy'):
            deploy._module_precheck(self.bundle, profile, self.root, self.runner)
        profile['version_policy'] = 'srcversion_and_payload'
        def legacy_runner(args, **kwargs):
            result = self.runner(args, **kwargs)
            if args[:3] == ['modinfo', '-F', 'version']:
                result['stdout'] = ''
            return result
        deploy._module_precheck(self.bundle, profile, self.root, legacy_runner)

    def test_legacy_module_wrong_name_or_srcversion_is_rejected(self):
        profile = copy.deepcopy(self.manifest['profiles']['gc2093'])
        profile.update(module_version=None, version_policy='srcversion_and_payload')
        for wrong in ('name', 'srcversion'):
            def wrong_runner(args, **kwargs):
                result = self.runner(args, **kwargs)
                if args[:3] == ['modinfo', '-F', 'version']:
                    result['stdout'] = ''
                elif args[:3] == ['modinfo', '-F', wrong]:
                    result['stdout'] = 'wrong'
                return result
            with self.subTest(field=wrong), self.assertRaisesRegex(RuntimeError, wrong + ' differs'):
                deploy._module_precheck(self.bundle, profile, self.root, wrong_runner)

    def test_legacy_module_policy_still_requires_payload_hash_and_srcversion(self):
        for missing in ('module_srcversion', 'sha256'):
            profile = copy.deepcopy(self.manifest['profiles']['gc2093'])
            profile.update(module_version=None, version_policy='srcversion_and_payload')
            if missing == 'sha256':
                profile['files'][0]['sha256'] = ''
            else:
                profile[missing] = ''
            with self.subTest(missing=missing), self.assertRaisesRegex(RuntimeError, 'srcversion and payload SHA256'):
                deploy._module_precheck(self.bundle, profile, self.root, self.runner)

    def test_runtime_only_checks_legacy_srcversion_even_without_version(self):
        self.manifest['profiles']['gc2093'].update(module_version=None, version_policy='srcversion_and_payload')
        self.snapshot['module'] = {'loaded_srcversion': 'WRONG'}
        self.assertTrue(self.plan('runtime')['blocked'])
        self.snapshot['module']['loaded_srcversion'] = 'ABCDEF'
        self.assertFalse(self.plan('runtime')['blocked'])

    def test_loaded_legacy_identity_requires_policy_and_source_identity(self):
        profile = self.manifest['profiles']['gc2093']
        profile.update(module_version=None, version_policy='srcversion_and_payload')
        self.assertTrue(deploy._loaded_matches(profile, {'loaded_srcversion': 'ABCDEF'}))
        self.assertFalse(deploy._loaded_matches(profile, {'loaded_srcversion': 'ABCDEF', 'loaded_version': 'unexpected-version'}))
        self.assertFalse(deploy._loaded_matches(profile, {'loaded_srcversion': ''}))
        profile.pop('version_policy')
        self.assertFalse(deploy._loaded_matches(profile, {'loaded_srcversion': 'ABCDEF'}))

    def test_original_unversioned_imx675_installs_with_shared_runtime(self):
        module_target = MODULE.replace('gc2093', 'imx675')
        overlay_target = OVERLAY.replace('gc2093', 'imx675')
        module = self.payload('payload/imx675.ko.xz', module_target, b'original-imx-module')
        overlay = self.payload('payload/imx675.dtbo', overlay_target, fdt(594000000))
        profile = dict(self.manifest['profiles']['gc2093'], sensor='imx675', product='ECM300',
                       module_name='imx675', overlay_name='imx675_transcend', module_version=None,
                       module_srcversion='F2AF92DA40C78943503F342', version_policy='srcversion_and_payload',
                       link_frequency_hz=594000000, lanes=4, files=[module, overlay])
        self.manifest['profiles']['imx675'] = profile
        self.manifest['runtime']['supported_profiles'].append('imx675')
        self.manifest['runtime']['files'].append(self.payload('payload/imx675.json',
            '/usr/local/share/libcamera/ipa/rpi/pisp/imx675.json', b'imx-tuning'))
        self.save_manifest()
        self.snapshot['module'] = {}
        self.snapshot['boot'] = {'live_sensor': ['gc2093'], 'live_frequency_hz': [660000000]}
        def imx_runner(args, **kwargs):
            result = self.runner(args, **kwargs)
            if args[0] == 'modinfo':
                if '-F' in args:
                    result['stdout'] = {'name': 'imx675', 'version': '',
                        'srcversion': profile['module_srcversion'], 'vermagic': KERNEL + ' SMP'}[args[2]]
                else:
                    result['stdout'] = str(common.mapped(self.root, module_target))
            elif args[0] == 'modprobe' and '-c' not in args:
                result['stdout'] = 'insmod ' + str(common.mapped(self.root, module_target))
            return result
        receipt = deploy.apply_plan(self.bundle, self.manifest, self.plan(sensor='imx675'), self.root, runner=imx_runner)
        self.assertEqual(receipt['status'], 'deployed_pending_reboot')
        self.assertEqual(receipt['sensor'], 'imx675')
        self.assertEqual(common.mapped(self.root, module_target).read_bytes(), b'original-imx-module')
        self.assertIn('dtoverlay=imx675_transcend', common.read_text(common.mapped(self.root, '/boot/firmware/config.txt')))
        self.assertTrue(common.mapped(self.root, '/usr/local/share/libcamera/ipa/rpi/pisp/gc2093.json').is_file())

    def test_exact_overlay_prefix_and_include_handling(self):
        self.write('/boot/firmware/config.txt', b'[pi5]\ninclude camera.txt\n[all]\ndtoverlay=vc4-kms-v3d\n')
        self.write('/boot/firmware/camera.txt', b'dtoverlay=gc2093-396-test\n')
        plan = self.plan()
        self.assertFalse(plan['blocked'])
        self.assertEqual(len(plan['config_files']), 2)
        self.apply(plan)
        self.assertIn('dtoverlay=vc4-kms-v3d', common.read_text(common.mapped(self.root, '/boot/firmware/config.txt')))
        self.assertTrue(common.read_text(common.mapped(self.root, '/boot/firmware/camera.txt')).startswith('# Transcend'))

    def test_busy_camera_stops_without_target_writes(self):
        self.snapshot['busy'] = [{'name': 'libcamera-hello'}]
        with self.assertRaisesRegex(RuntimeError, 'blocked'):
            self.apply()
        self.assertFalse(common.mapped(self.root, MODULE).exists())

    def test_unsupported_imx675_is_blocked(self):
        self.assertTrue(self.plan(sensor='imx675')['blocked'])

    def test_payload_change_is_rejected_before_target_writes(self):
        plan = self.plan()
        (self.bundle / self.entry_module['source']).write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'hash differs'):
            self.apply(plan)
        self.assertFalse(common.mapped(self.root, MODULE).exists())

    def test_tampered_plan_cannot_redirect_a_write(self):
        plan = self.plan()
        plan['entries'][0]['target'] = '/etc/shadow'
        with self.assertRaisesRegex(RuntimeError, 'plan changed'):
            self.apply(plan)
        self.assertFalse(common.mapped(self.root, MODULE).exists())

    def test_stale_plan_detects_external_changes(self):
        plan = self.plan()
        self.write('/boot/firmware/config.txt', b'[all]\n# operator edited\n')
        with self.assertRaisesRegex(RuntimeError, 'plan changed'):
            self.apply(plan)

    def test_initramfs_sensor_conflict_blocks_before_payload(self):
        self.write('/boot/firmware/config.txt', b'include extra.txt\n')
        self.write('/boot/firmware/extra.txt', b'initramfs initramfs_2712 followkernel\n')
        self.write('/boot/firmware/initramfs_2712', b'fake-archive')
        with self.assertRaisesRegex(RuntimeError, 'Initramfs contains'):
            self.apply()
        self.assertFalse(common.mapped(self.root, MODULE).exists())

    def test_modprobe_install_rule_blocks_before_payload(self):
        self.rules = 'install gc2093 /some/custom/script\n'
        with self.assertRaisesRegex(RuntimeError, 'modprobe rule'):
            self.apply()
        self.assertFalse(common.mapped(self.root, MODULE).exists())

    def test_large_modprobe_output_late_conflict_is_detected(self):
        def streaming_runner(args, **kwargs):
            if args == ['modprobe', '-c']:
                return common.run([sys.executable, '-c',
                    'import sys; sys.stdout.write("alias unrelated unrelated\\n" * 50000); '
                    'print("install gc2093 /custom-loader")'], **kwargs)
            return self.runner(args, **kwargs)
        with self.assertRaisesRegex(RuntimeError, 'modprobe rule'):
            deploy.apply_plan(self.bundle, self.manifest, self.plan(), self.root, runner=streaming_runner)
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        self.assertFalse(common.mapped(self.root, deploy.BACKUPS).exists())

    def test_large_modprobe_and_initramfs_streams_allow_unrelated_entries(self):
        self.write('/boot/firmware/config.txt', b'auto_initramfs=1\n')
        self.write('/boot/firmware/initramfs_2712', b'fake-archive')
        def streaming_runner(args, **kwargs):
            if args[:2] == ['modprobe', '-c'] or args[0] == 'lsinitramfs':
                return common.run([sys.executable, '-c',
                    'import sys; sys.stdout.write("unrelated/path/other.ko.xz\\n" * 50000)'], **kwargs)
            return self.runner(args, **kwargs)
        deploy._module_precheck(self.bundle, self.manifest['profiles']['gc2093'], self.root, streaming_runner)

    def test_large_initramfs_late_sensor_is_detected(self):
        self.write('/boot/firmware/config.txt', b'auto_initramfs=1\n')
        self.write('/boot/firmware/initramfs_2712', b'fake-archive')
        def streaming_runner(args, **kwargs):
            if args[0] == 'lsinitramfs':
                return common.run([sys.executable, '-c',
                    'import sys; sys.stdout.write("usr/lib/modules/unrelated.ko.xz\\n" * 50000); '
                    'print("usr/lib/modules/test/gc2093.ko.xz")'], **kwargs)
            return self.runner(args, **kwargs)
        with self.assertRaisesRegex(RuntimeError, 'Initramfs contains'):
            deploy._module_precheck(self.bundle, self.manifest['profiles']['gc2093'], self.root, streaming_runner)

    def test_cache_failure_rolls_back_files_and_preserves_receipt(self):
        before = common.mapped(self.root, '/boot/firmware/config.txt').read_bytes()
        self.fail_once = 'depmod'
        with self.assertRaisesRegex(RuntimeError, 'Deployment failed'):
            self.apply()
        self.assertEqual(common.mapped(self.root, '/boot/firmware/config.txt').read_bytes(), before)
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        receipts = list(common.mapped(self.root, deploy.RECEIPTS).glob('*.json'))
        receipt = json.loads(receipts[0].read_text())
        self.assertEqual(receipt['status'], 'failed')
        self.assertEqual(receipt['rollback'], 'files_restored_and_caches_refreshed')

    def test_wrong_module_resolution_rolls_back(self):
        self.resolve_wrong = True
        with self.assertRaisesRegex(RuntimeError, 'Deployment failed'):
            self.apply()
        self.assertFalse(common.mapped(self.root, MODULE).exists())

    def test_runtime_precheck_failure_prevents_system_changes(self):
        self.fail_once = 'ldd'
        with self.assertRaisesRegex(RuntimeError, 'Check failed'):
            self.apply()
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        self.assertFalse(common.mapped(self.root, deploy.BACKUPS).exists())

    def test_staged_base_library_hash_mismatch_prevents_writes(self):
        def wrong_hash_runner(args, **kwargs):
            result = self.runner(args, **kwargs)
            stage = kwargs.get('env', {}).get('LD_LIBRARY_PATH')
            if args[0] == 'ldd' and str(args[-1]).endswith('libcamera-hello') and stage:
                (Path(stage) / 'libcamera-base.so.0.5').write_bytes(b'wrong-base-build')
            return result
        with self.assertRaisesRegex(RuntimeError, 'library identity differs: libcamera-base'):
            deploy.apply_plan(self.bundle, self.manifest, self.plan(), self.root, runner=wrong_hash_runner)
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        self.assertFalse(common.mapped(self.root, deploy.BACKUPS).exists())

    def test_ipa_signature_is_verified_but_not_passed_to_ldd(self):
        signature = next(e for e in self.manifest['runtime']['files'] if e['target'].endswith('.sign'))
        content = bytes(range(256)) * 2
        (self.bundle / signature['source']).write_bytes(content)
        signature['sha256'] = hashlib.sha256(content).hexdigest()
        self.save_manifest()
        self.apply()
        self.assertEqual(common.mapped(self.root, signature['target']).read_bytes(), content)
        checked = [args[-1] for args, _ in self.calls if args[0] == 'ldd']
        self.assertTrue(any(path.endswith('/ipa_rpi_pisp.so') or path.endswith('\\ipa_rpi_pisp.so') for path in checked))
        self.assertFalse(any(path.endswith('.sign') for path in checked))

    def test_modified_ipa_signature_blocks_before_target_writes(self):
        signature = next(e for e in self.manifest['runtime']['files'] if e['target'].endswith('.sign'))
        (self.bundle / signature['source']).write_bytes(b'tampered-signature')
        with self.assertRaisesRegex(ValueError, 'hash differs'):
            self.apply()
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        self.assertFalse(common.mapped(self.root, deploy.BACKUPS).exists())

    def test_postcheck_mixed_base_library_resolution_rolls_back(self):
        before = common.mapped(self.root, '/boot/firmware/config.txt').read_bytes()
        def mixed_runner(args, **kwargs):
            result = self.runner(args, **kwargs)
            if args[0] == 'ldd' and not kwargs.get('env', {}).get('LD_LIBRARY_PATH'):
                expected = str(common.mapped(self.root, '/usr/local/lib/aarch64-linux-gnu/libcamera-base.so.0.5'))
                result['stdout'] = result['stdout'].replace(expected, '/old/libcamera-base.so.0.5')
            return result
        with self.assertRaisesRegex(RuntimeError, 'Deployment failed.*library identity differs: libcamera-base'):
            deploy.apply_plan(self.bundle, self.manifest, self.plan(), self.root, runner=mixed_runner)
        self.assertEqual(common.mapped(self.root, '/boot/firmware/config.txt').read_bytes(), before)
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        receipt = json.loads(next(common.mapped(self.root, deploy.RECEIPTS).glob('*.json')).read_text())
        self.assertEqual(receipt['rollback'], 'files_restored_and_caches_refreshed')

    def test_restore_uses_backup_id_and_returns_original_files(self):
        before = common.mapped(self.root, '/boot/firmware/config.txt').read_bytes()
        receipt = self.apply()
        restored = deploy.restore(receipt['backup_id'], self.root, runner=self.runner)
        self.assertEqual(restored['status'], 'restored_pending_reboot')
        self.assertFalse(common.mapped(self.root, MODULE).exists())
        self.assertEqual(common.mapped(self.root, '/boot/firmware/config.txt').read_bytes(), before)

    def test_restore_rejects_path_and_manual_target_changes(self):
        with self.assertRaisesRegex(ValueError, 'backup ID'):
            deploy.restore('../elsewhere', self.root, runner=self.runner)
        receipt = self.apply()
        self.write('/boot/firmware/config.txt', b'newer-manual-config')
        with self.assertRaisesRegex(RuntimeError, 'changed since'):
            deploy.restore(receipt['backup_id'], self.root, runner=self.runner)
        self.assertEqual(common.mapped(self.root, '/boot/firmware/config.txt').read_bytes(), b'newer-manual-config')

    def test_fixture_without_fake_runner_is_refused(self):
        with self.assertRaisesRegex(PermissionError, 'fake runner'):
            deploy.apply_plan(self.bundle, self.manifest, self.plan(), self.root)

    def test_second_identical_install_is_idempotent_but_pending_boot(self):
        self.apply()
        plan = self.plan()
        self.assertFalse(plan['entries'])
        self.assertTrue(plan['needs_reboot'])

    def test_same_loaded_version_different_srcversion_stays_pending(self):
        self.apply()
        self.snapshot['module'] = {'loaded_version': 'validated.1', 'loaded_srcversion': 'CHANGED'}
        self.snapshot['boot']['live_frequency_hz'] = [660000000]
        plan = self.plan()
        self.assertFalse(plan['entries'])
        self.assertTrue(plan['needs_reboot'])

    def test_unrelated_setting_in_managed_block_is_not_silently_deleted(self):
        self.write('/boot/firmware/config.txt', b'# BEGIN Transcend ECM managed camera\n[all]\ndtoverlay=vc4-kms-v3d\n# END Transcend ECM managed camera\n')
        plan = self.plan()
        self.assertTrue(plan['blocked'])
        self.assertFalse(plan['config_files'])


class StreamingCommandTests(unittest.TestCase):
    def test_missing_linux_system_command_uses_fixed_fallback_without_path_edit(self):
        from ecm import common as shared
        lookups = []
        def which(name, path=None):
            lookups.append((name, path))
            return sys.executable if path else None
        with mock.patch.object(shared.sys, 'platform', 'linux'), mock.patch.object(shared.shutil, 'which', side_effect=which):
            result = shared.run(['modinfo', '-c', 'print("fallback-ok")'])
        self.assertEqual(result['stdout'].strip(), 'fallback-ok')
        self.assertEqual(lookups, [('modinfo', None), ('modinfo', '/usr/sbin:/sbin:/usr/bin:/bin:/usr/local/sbin:/usr/local/bin')])

    def test_explicit_command_path_is_not_rewritten(self):
        with mock.patch.object(common.shutil, 'which') as which:
            result = common.run([sys.executable, '-c', 'print("explicit-ok")'])
        self.assertEqual(result['stdout'].strip(), 'explicit-ok')
        which.assert_not_called()

    def test_filter_keeps_late_match_and_unterminated_final_line(self):
        result = common.run([sys.executable, '-c',
            'import sys; sys.stdout.write("irrelevant\\n" * 50000 + "gc2093 final")'],
            stdout_filter=lambda line: 'gc2093' in line)
        self.assertEqual(result['returncode'], 0)
        self.assertEqual(result['stdout'], 'gc2093 final')
        self.assertFalse(result.get('truncated'))

    def test_filter_does_not_hide_oversized_line_or_stderr(self):
        for script in ('import sys; sys.stdout.write("x" * 70000)',
                       'import sys; sys.stderr.write("x" * 300000)'):
            with self.subTest(script=script):
                with self.assertRaisesRegex(RuntimeError, 'Check failed'):
                    deploy._run(common.run, [sys.executable, '-c', script], stdout_filter=lambda line: False)

    def test_filter_exception_is_rejected_as_incomplete(self):
        def broken_filter(line):
            raise ValueError('bad filter')
        with self.assertRaisesRegex(RuntimeError, 'Check failed'):
            deploy._run(common.run, [sys.executable, '-c', 'print("line")'], stdout_filter=broken_filter)


if __name__ == '__main__':
    unittest.main()
