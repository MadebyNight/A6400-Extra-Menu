"""Offline boot and interrupted-install checks in isolated temporary directories."""

import base64
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
from types import ModuleType


ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('scope_packages_recovery', ROOT / 'v5-tab7/tools/build_v5_packages.py')
packages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packages)
spec = importlib.util.spec_from_file_location('scope_deployer_recovery', ROOT / 'tools/pmca_deploy_v3_clite.py')
deployer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deployer)


BUSYBOX = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
root = Path(os.environ['SCOPE_FIXTURE'])
name, args = sys.argv[1], sys.argv[2:]
if name == 'mount':
    (root / 'proc/mounts').write_text('none ' + str(root / 'ram') + ' tmpfs rw 0 0\n')
    sys.exit(0)
if name == 'sleep':
    sys.exit(0)
os.execvp(name, [name] + args)
'''


class UpgradeFixtureTests(unittest.TestCase):
    def test_recovery_rejects_faults_and_unexpected_reboots_even_after_liveview(self):
        spec = importlib.util.spec_from_file_location('recovery_qemu', ROOT / 'integration/tools/scope_recovery_qemu.py')
        recovery = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(recovery)
        boot = b'[    0.000000] Machine: ARM-CXD900X0\r\n'
        ready = b'TAB7_MLV2_BOOT_OK\n__RECOVERY_RC=0\n'
        recovery.verify_boot_log(boot + ready)
        for invalid in (b'', ready, boot + boot + ready, boot + b'Entering exception monitor.\n' + boot + ready,
                        boot + b'Unhandled fault: page domain fault\n' + ready, boot + ready + b'Kernel panic'):
            with self.subTest(log=invalid), self.assertRaises(RuntimeError):
                recovery.verify_boot_log(invalid)

    def test_staged_upgrade_requires_distinct_verified_base_and_same_hook(self):
        spec = importlib.util.spec_from_file_location('recovery_qemu', ROOT / 'integration/tools/scope_recovery_qemu.py')
        recovery = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(recovery)
        with tempfile.TemporaryDirectory() as directory:
            previous = Path(directory)
            hook = b'same hook'
            (previous / 'a6400-autoexec.so').write_bytes(hook)
            boot, bundle = previous / 'boot', previous / 'bundle'
            boot.write_bytes(b'test boot')
            bundle.write_bytes(bytes(range(256)))
            old = {'package_id': 'a' * 16, 'boot_tar_sha256': 'a' * 64}
            new = {'package_id': 'b' * 16}
            with mock.patch.object(deployer, 'read_package', return_value=(old, boot, bundle, [], [])):
                _, _, lines, info = recovery.prepare_upgrade(deployer, previous, new, boot, bundle, hook)
                self.assertEqual(info['from'], old['package_id'])
                self.assertTrue(lines.endswith(b'\n'))
                self.assertTrue(all(len(line) == 64 for line in lines.splitlines()[:-1]))
                payload = base64.b64decode(lines)
                self.assertEqual(info['upload_sha256'], hashlib.sha256(payload).hexdigest())
                self.assertEqual((info['tgz_bytes'], info['encoded_bytes']), (len(payload), len(lines)))
                with tarfile.open(fileobj=io.BytesIO(payload), mode='r:gz') as archive:
                    self.assertEqual(archive.extractfile('new-autoexec.so').read(), hook)
                    self.assertEqual(archive.extractfile('new-autoexec.sh').read(), boot.read_bytes())
                    self.assertEqual(archive.extractfile('new-boot.tar').read(), bundle.read_bytes())
                for target, replacement in ((old, hook), (new, b'other hook')):
                    with self.assertRaisesRegex(ValueError, 'distinct bundles'):
                        recovery.prepare_upgrade(deployer, previous, target, boot, bundle, replacement)
                old['boot_tar_sha256'] = 'c' * 64
                with self.assertRaisesRegex(ValueError, 'distinct bundles'):
                    recovery.prepare_upgrade(deployer, previous, new, boot, bundle, hook)


@unittest.skipUnless(os.name == 'posix', 'Requires an isolated POSIX shell')
class ScopeRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def boot_fixture(self):
        root = self.root
        for directory in ('ram', 'flash', 'usr/lib', 'proc/143'):
            (root / directory).mkdir(parents=True)
        (root / 'proc/143/comm').write_text('im.elf\n')
        (root / 'proc/143/maps').write_text('\n'.join('/usr/lib/' + name for name in
                                                    ('libtestcmd.so', 'viewUnified2.so', 'libObj.so')) + '\n')
        (root / 'proc/mounts').write_text('')
        (root / 'usr/lib/libObj.so').write_bytes(bytes(20860436))
        (root / 'usr/lib/viewUnified2.so').write_bytes(bytes(11530552))
        busybox = root / 'busybox'
        busybox.write_text('#!' + sys.executable + '\n' + BUSYBOX.split('\n', 1)[1])
        busybox.chmod(0o700)
        stage = root / 'payload'
        stage.mkdir()
        guard = stage / 'mlv2_guard_compact.elf'
        guard.write_text('#!/bin/sh\necho "guard $1" >> "$SCOPE_FIXTURE/events"\n'
                         'echo "STATE hooks=stock"\n'
                         'if test "$1" = "install"; then exit "${SCOPE_INSTALL_RESULT:-0}"; fi\n'
                         'echo "MLV2_RESULT=0 changed=0"\n')
        guard.chmod(0o700)
        helper = stage / 'freekb.elf'
        helper.write_text('#!/bin/sh\nif test "$1" = "--sd-guard"; then\n'
                          'exit "${SCOPE_SD_RESULT:-0}"\nfi\necho "${SCOPE_FREE_KB:-9999}"\n')
        helper.chmod(0o700)
        for name in ('core.bin', 'mlv2.req', 'FilmSimLUT.mod', 'SD_LUT_Pack.mod', 'ModsTabLook_2019.mod',
                     'ShutterSound_2019.mod'):
            (stage / name).write_text('fixture')
        bundle = root / 'flash/a6400-film-boot-v15.tar'
        with tarfile.open(bundle, 'w:gz') as archive:
            for path in stage.iterdir():
                archive.add(path, arcname=path.name)
        script = packages.make_bootstrap_sh('fixture', hashlib.sha256(bundle.read_bytes()).hexdigest(),
                                            bundle.stat().st_size)
        paths = {'/bin/busybox': str(busybox), '/tmp_bt': str(root / 'ram'),
                 '/tmp/': str(root / 'flash') + '/', '/usr/lib/': str(root / 'usr/lib') + '/',
                 '/proc/': str(root / 'proc') + '/'}
        script = re.sub('|'.join(re.escape(name) for name in paths), lambda match: paths[match[0]], script)
        path = root / 'boot.sh'
        path.write_text(script)
        return path

    def run_boot(self, path, **options):
        return subprocess.run(['sh', str(path)], env={**os.environ, 'SCOPE_FIXTURE': str(self.root), **options},
                              capture_output=True, text=True, timeout=15)

    def test_guard_consumes_attach_sigstop_after_other_signals_and_eintr(self):
        compiler = shutil.which('cc')
        if not compiler:
            self.skipTest('Host C compiler unavailable')
        # Only substitute the kernel calls: execute the actual guard barrier,
        # including enumerate, wait, timeout bookkeeping and reverse detach.
        source = self.root / 'guard-signals.c'
        source.write_text(r'''
#define _DEFAULT_SOURCE
#define ptrace simulated_ptrace
#define waitpid simulated_waitpid
#define main guard_main
#include "mlv2_guard.c"
#undef main
#include <stdarg.h>
static unsigned phase[2], attached_now, continued, detached_now, interrupted, scenario;
long simulated_ptrace(enum __ptrace_request request, ...) {
    va_list args; va_start(args, request);
    pid_t pid = va_arg(args, pid_t);
    (void)va_arg(args, void *);
    void *data = va_arg(args, void *);
    va_end(args);
    unsigned index = (unsigned)pid - 17;
    if (index >= 2) abort();
    if (request == PTRACE_ATTACH) { attached_now++; return 0; }
    if (request == PTRACE_CONT) {
        if (phase[index] != 1 || (uintptr_t)data != SIGUSR1) abort();
        continued++;
        return 0;
    }
    if (request == PTRACE_DETACH) {
        /* Detaching before SIGSTOP leaves a pending attach stop. */
        if (phase[index] != 2 || data) abort();
        detached_now++;
        return 0;
    }
    abort();
}
pid_t simulated_waitpid(pid_t pid, int *status, int options) {
    if ((options & (__WALL | WNOHANG)) != (__WALL | WNOHANG)) abort();
    if (!interrupted++) { errno = EINTR; return -1; }
    unsigned index = (unsigned)pid - 17;
    if (scenario == 1 && attached_now == 2) { *status = 0; return pid; }
    if (phase[index]++ == 0) *status = (SIGUSR1 << 8) | 0x7f;
    else { phase[index] = 2; *status = (SIGSTOP << 8) | 0x7f; }
    return pid;
}
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    scenario = (unsigned)atoi(argv[2]);
    if (snprintf(proc_dir, sizeof(proc_dir), "%s", argv[1]) >= (int)sizeof(proc_dir)) return 3;
    int result = freeze();
    if (scenario == 1) {
        if (result != -94 || resume() || attached_now != 2 || continued != 1 || detached_now != 1) return 4;
    } else {
        if (result || attached_now != 2 || continued != 2 || resume() || detached_now != 2) return 5;
        /* A second resume must not detach a thread twice. */
        if (resume() || detached_now != 2) return 6;
    }
    for (unsigned i = 0; i < attached; i++) if (owned[i]) return 7;
    puts("ATTACH_SIGNAL_OK");
    return 0;
}
''')
        binary = self.root / 'guard-signals'
        subprocess.run([compiler, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-I', str(ROOT / 'v5-tab7/mlv2'), str(source), '-o', str(binary)], check=True)
        with tempfile.TemporaryDirectory(prefix='g', dir='/tmp') as directory:
            task = Path(directory) / 'task'
            task.mkdir()
            for tid in (17, 18):
                (task / str(tid)).mkdir()
            for scenario in (0, 1):
                with self.subTest(scenario=scenario):
                    result = subprocess.run([str(binary), directory, str(scenario)],
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('ATTACH_SIGNAL_OK', result.stdout)

    def test_boot_control_reaches_install_and_disarms_guard(self):
        path = self.boot_fixture()
        completed = self.run_boot(path)
        log = (self.root / 'ram/a6400-film-boot.log').read_text()
        self.assertEqual(completed.returncode, 0, completed.stderr + log)
        self.assertEqual((self.root / 'events').read_text(), 'guard check\nguard install\n')
        self.assertIn('TAB7_MLV2_BOOT_OK', log)
        self.assertFalse((self.root / 'flash/a6400-boot.guard').exists())

    def test_boot_rejects_unknown_sd_result_before_loader_install(self):
        path = self.boot_fixture()
        for result in ('1', '126', '139'):
            with self.subTest(result=result):
                shutil.rmtree(self.root / 'ram')
                (self.root / 'ram').mkdir()
                completed = self.run_boot(path, SCOPE_SD_RESULT=result)
                self.assertNotEqual(completed.returncode, 0)
                self.assertFalse((self.root / 'events').exists())

    def test_boot_guard_write_failure_stops_before_loader_install(self):
        path = self.boot_fixture()
        # A directory at the file path also rejects shell redirection under root.
        (self.root / 'flash/a6400-boot.guard').mkdir()
        completed = self.run_boot(path)
        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse((self.root / 'events').exists())

    def test_boot_no_card_and_killswitch_skip_loader(self):
        path = self.boot_fixture()
        for code in ('10', '11'):
            with self.subTest(code=code):
                shutil.rmtree(self.root / 'ram')
                (self.root / 'ram').mkdir()
                self.assertEqual(self.run_boot(path, SCOPE_SD_RESULT=code).returncode, 0)
                self.assertFalse((self.root / 'events').exists())

    def test_two_failed_installs_disable_third_boot(self):
        path = self.boot_fixture()
        for attempt in range(3):
            shutil.rmtree(self.root / 'ram')
            (self.root / 'ram').mkdir()
            completed = self.run_boot(path, SCOPE_INSTALL_RESULT='1')
            self.assertEqual(completed.returncode, 0 if attempt == 2 else 1)
        self.assertEqual((self.root / 'events').read_text().count('guard install'), 2)
        self.assertEqual((self.root / 'flash/a6400-boot.guard').read_text(), '2\n')

    def test_malformed_guard_preserves_protection(self):
        path = self.boot_fixture()
        (self.root / 'flash/a6400-boot.guard').write_text('broken')
        self.assertNotEqual(self.run_boot(path).returncode, 0)
        self.assertFalse((self.root / 'events').exists())

    def test_install_interrupted_at_every_step_is_disabled_and_retryable(self):
        steps = deployer.build_install_steps(True, [])
        flash, ram = self.root / 'flash', self.root / 'ram/v3c_up'
        flash.mkdir()
        ram.mkdir(parents=True)
        files = {'a6400-autoexec.so': 'new-autoexec.so', 'autoexec.sh': 'new-autoexec.sh',
                 'a6400-film-boot-v15.tar': 'new-boot.tar'}
        for index, step in enumerate(steps):
            for name, staged in files.items():
                (flash / name).write_text('old ' + name)
                (ram / staged).write_text('new ' + name)
            (flash / 'ld.so.preload').write_text('/etc/other.so\n/etc/a6400-autoexec.so\n')
            mapped = [re.sub(r'/(etc|tmp_bt|tmp)/',
                             lambda match: str(self.root / ('ram' if match[1] == 'tmp_bt' else 'flash')) + '/',
                             command).replace('/bin/busybox ', '') for command in steps]
            with self.subTest(interrupted_after=index):
                result = subprocess.run(['sh', '-e', '-c', '\n'.join(mapped[:index + 1])],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((flash / 'disable_hook').is_file())
                result = subprocess.run(['sh', '-e', '-c', '\n'.join(mapped)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                for name in files:
                    self.assertEqual((flash / name).read_text(), 'new ' + name)
                self.assertEqual((flash / 'ld.so.preload').read_text(),
                                 '/etc/other.so\n' + str(flash / 'a6400-autoexec.so') + '\n')
                self.assertTrue((flash / 'disable_hook').is_file())

    def test_install_stays_disabled_until_all_files_are_verified(self):
        steps = deployer.build_install_steps(True, [])
        self.assertFalse(any('rm -f /tmp/disable_hook' in step for step in steps))

    def test_ram_load_commands_only_stage_into_tmpfs(self):
        steps = deployer.build_ram_load_steps()
        self.assertTrue(steps)
        for step in steps:
            self.assertNotIn('/etc/', step)
            self.assertNotIn('/tmp/', step)
            self.assertLessEqual(len(step), deployer.MAX_SHELL_CMD_LEN)
        self.assertIn('/tmp_bt/mlv2/guard check /tmp_bt/mlv2/mlv2.req', steps)
        self.assertIn('/tmp_bt/mlv2/guard install /tmp_bt/mlv2/mlv2.req', steps)

    def test_package_backup_preserves_active_bundle(self):
        source = packages.patch_pmca_deployer((ROOT / 'tools/pmca_deploy_v3_clite.py').read_text())
        import ast

        tree = ast.parse(source)
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and
                        node.name == 'build_backup_steps')
        namespace = {'HOOK_CAMERA_PATH': deployer.HOOK_CAMERA_PATH}
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<packaged-deployer>', 'exec'), namespace)
        text = '\n'.join(namespace['build_backup_steps']())
        self.assertNotIn('rm -f /tmp/a6400-film-boot-v15.tar\n', text + '\n')

    def test_out_of_space_preserves_old_file_and_disabled_state(self):
        flash = self.root / 'flash'
        flash.mkdir()
        destination = flash / 'a6400-film-boot-v15.tar'
        destination.write_bytes(b'old verified bundle')
        (flash / 'disable_hook').touch()
        source = self.root / 'new.tar'
        source.write_bytes(b'new bundle')
        for command in deployer.atomic_copy_steps(str(source), str(destination), '644'):
            command = command.replace('/bin/busybox ', '')
            if command.startswith('cp '):
                # /dev/full returns ENOSPC even when tests run as root.
                command = f'cat {source} > /dev/full'
            result = subprocess.run(['sh', '-c', command], capture_output=True)
            if result.returncode:
                break
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(destination.read_bytes(), b'old verified bundle')
        self.assertTrue((flash / 'disable_hook').exists())

    def test_finish_enable_occurs_after_final_verification_in_main(self):
        source = (ROOT / 'tools/pmca_deploy_v3_clite.py').read_text(encoding='utf-8').split('def main():', 1)[1]
        self.assertGreater(source.index('finish_install(cam)'), source.index('"FINAL_PRELOAD"'))
        self.assertGreater(source.index('finish_install(cam)'), source.index('f"FINAL_'))
        self.assertGreater(source.index('build_backup_steps()'), source.index('"VERIFY_TGZ"'))

    def test_main_keeps_disabled_on_install_and_final_verification_failure(self):
        boot = self.root / 'boot.sh'
        bundle = self.root / 'boot.tar'
        hook = self.root / 'hook.so'
        boot.write_bytes(b'#!/bin/sh\n')
        bundle.write_bytes(b'bundle')
        hook.write_bytes(b'hook')
        usb = ModuleType('pmca.commands.usb')
        usb.senserShellCommand = lambda **options: options['complete'](mock.Mock())
        failures = [f'INSTALL_{index}' for index in range(len(deployer.build_install_steps(True, [])))]
        failures += ['FINAL_autoexec.sh', 'FINAL_a6400-film-boot-v15.tar', 'FINAL_a6400-autoexec.so',
                     'FINAL_PRELOAD', None]
        for failure in failures:
            events = []

            def command(cam, text, label, **options):
                events.append(label)
                if label == failure:
                    raise RuntimeError('injected command failure')
                return deployer.HOOK_CAMERA_PATH if label == 'FINAL_PRELOAD' else ''

            def verify(cam, path, data, label, algo):
                command(cam, path, label)

            with self.subTest(failure=failure), mock.patch.dict(sys.modules, {'pmca.commands.usb': usb}), \
                    mock.patch.object(sys, 'argv', ['deploy', str(self.root), '--install-hook', str(hook), '--yes']), \
                    mock.patch.object(deployer, 'read_package', return_value=({'package_id': 'test'}, boot, bundle, [], [])), \
                    mock.patch.object(deployer, 'detect_camera_hash_algo', return_value='sha256'), \
                    mock.patch.object(deployer, 'detect_camera_b64_mode', return_value='busybox'), \
                    mock.patch.object(deployer, 'check_package_charo_notice', return_value=True), \
                    mock.patch.object(deployer, 'must_cmd', side_effect=command), \
                    mock.patch.object(deployer, 'run_cmd', return_value=('', 0)), \
                    mock.patch.object(deployer, 'verify_camera_file', side_effect=verify), \
                    mock.patch.object(deployer, 'upload_b64_chunks'), \
                    mock.patch.object(deployer, 'verify_uploaded_b64_lines', return_value=(1, 8)), \
                    mock.patch.object(deployer.time, 'sleep'), mock.patch('builtins.print'):
                if failure:
                    with self.assertRaises(SystemExit) as error:
                        deployer.main()
                    self.assertEqual(error.exception.code, 2)
                    self.assertNotIn('ENABLE_VERIFIED_INSTALL', events)
                else:
                    deployer.main()
                    self.assertGreater(events.index('ENABLE_VERIFIED_INSTALL'), events.index('FINAL_PRELOAD'))
                self.assertLess(events.index('DISABLE_DURING_INSTALL'), events.index('INSTALL_0'))

    def test_package_corruption_and_unsafe_archive_rejected_locally(self):
        root = self.root
        (root / 'persistent').mkdir()
        script = b'#!/bin/sh\nexit 0\n'
        (root / 'bootstrap-local.sh').write_bytes(script)
        for kind in ('valid', 'corrupt-artifact', 'traversal', 'duplicate', 'symlink'):
            with self.subTest(kind=kind):
                name = '../core.bin' if kind == 'traversal' else 'core.bin'
                payload = b'payload'
                entry = tarfile.TarInfo(name)
                entry.size = len(payload)
                if kind == 'symlink':
                    entry.type, entry.linkname, entry.size = tarfile.SYMTYPE, '/etc/ld.so.preload', 0
                output = io.BytesIO()
                with tarfile.open(fileobj=output, mode='w:gz') as archive:
                    archive.addfile(entry, io.BytesIO(payload))
                    if kind == 'duplicate':
                        archive.addfile(entry, io.BytesIO(payload))
                bundle = output.getvalue()
                (root / 'persistent/a6400-film-boot-v15.tar').write_bytes(bundle)
                manifest = {'bootstrap_sha256': hashlib.sha256(script).hexdigest(),
                            'boot_tar_sha256': hashlib.sha256(bundle).hexdigest(), 'boot_tar_bytes': len(bundle),
                            'artifacts': [{'dest': name, 'size': len(payload),
                                           'sha256': hashlib.sha256(payload).hexdigest()}]}
                if kind == 'corrupt-artifact':
                    manifest['artifacts'][0]['sha256'] = '0' * 64
                (root / 'manifest.json').write_text(json.dumps(manifest))
                if kind == 'valid':
                    self.assertEqual(deployer.read_package(root)[3], [(name, payload)])
                else:
                    with self.assertRaises(ValueError):
                        deployer.read_package(root)

    def test_preserved_bootstrap_uses_the_same_checks(self):
        text = packages.make_bootstrap_sh('fixture', '0' * 64, 1)
        self.assertEqual(packages.harden_bootstrap(text), text)
        for anchor in ('fail sd_guard_error', 'fail boot_guard_write', 'fail boot_guard_sync',
                       'fail boot_guard_invalid'):
            self.assertIn(anchor, text)

    def test_sd_helper_rejects_unreadable_and_incomplete_roots(self):
        if not shutil.which('cc'):
            self.skipTest('C compiler unavailable')
        executable = self.root / 'freekb'
        subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-O2',
                        str(ROOT / 'v5-tab7/tools/freekb.c'), '-o', str(executable)], check=True)
        for scenario in ('fat16-clear', 'fat16-kill', 'fat16-truncated', 'mbr-invalid',
                         'fat32-cycle', 'exfat-clear', 'exfat-incomplete', 'gpt-clear',
                         'gpt-kill-ninth', 'gpt-truncated', 'gpt-table-overflow',
                         'gpt-partition-overflow', 'gpt-scan-limit'):
            with self.subTest(scenario=scenario):
                data = bytearray(0x12000)
                data[510:512] = b'\x55\xaa'
                expected = 12
                if scenario.startswith('fat16'):
                    data[54:62] = b'FAT16   '
                    struct.pack_into('<HBHBHH', data, 11, 512, 1, 1, 1, 16, 0)
                    struct.pack_into('<H', data, 22, 1)
                    expected = 0
                    if scenario == 'fat16-kill':
                        data[1024:1035] = b'A6400OFF   '
                        data[1035] = 0x20
                        expected = 10
                    if scenario == 'fat16-truncated':
                        data = data[:1024]
                        expected = 12
                elif scenario == 'fat32-cycle':
                    data[82:90] = b'FAT32   '
                    struct.pack_into('<HBHB', data, 11, 512, 1, 1, 1)
                    struct.pack_into('<I', data, 36, 1)
                    struct.pack_into('<I', data, 44, 2)
                    struct.pack_into('<I', data, 512 + 8, 2)
                    data[1024:1536] = b'\xe5' * 512
                elif scenario.startswith('exfat'):
                    data[3:11] = b'EXFAT   '
                    struct.pack_into('<5I', data, 80, 1, 1, 2, 2, 2)
                    data[108:110] = bytes((9, 8))
                    expected = 0
                    if scenario == 'exfat-incomplete':
                        data[1024:1024 + 65536] = b'\x81' * 65536
                        expected = 12
                elif scenario.startswith('gpt'):
                    data[450] = 0xee
                    data[512:520] = b'EFI PART'
                    struct.pack_into('<QII', data, 512 + 72, 2, 128, 128)
                    data[1024] = 1
                    struct.pack_into('<Q', data, 1024 + 32, 64)
                    partition = 64 * 512
                    data[partition + 54:partition + 62] = b'FAT16   '
                    data[partition + 510:partition + 512] = b'\x55\xaa'
                    struct.pack_into('<HBHBHH', data, partition + 11, 512, 1, 1, 1, 16, 0)
                    struct.pack_into('<H', data, partition + 22, 1)
                    if scenario == 'gpt-clear':
                        expected = 0
                    elif scenario == 'gpt-kill-ninth':
                        data[1024] = 0
                        ninth = 1024 + 8 * 128
                        data[ninth] = 1
                        struct.pack_into('<Q', data, ninth + 32, 64)
                        data[partition + 1024:partition + 1035] = b'A6400OFF   '
                        data[partition + 1035] = 0x20
                        expected = 10
                    elif scenario == 'gpt-truncated':
                        # The first partition is valid, but a later table read fails.
                        struct.pack_into('<QII', data, 512 + 72, 128, 128, 128)
                        data[128 * 512:128 * 512 + 128] = data[1024:1152]
                        data = data[:128 * 512 + 128]
                    elif scenario == 'gpt-table-overflow':
                        struct.pack_into('<Q', data, 512 + 72, 0xffffffffffffffff)
                    elif scenario == 'gpt-partition-overflow':
                        struct.pack_into('<Q', data, 1024 + 32, 0xffffffffffffffff)
                    elif scenario == 'gpt-scan-limit':
                        struct.pack_into('<I', data, 512 + 80, 129)
                path = self.root / (scenario + '.img')
                path.write_bytes(data)
                original = hashlib.sha256(data).hexdigest()
                result = subprocess.run([str(executable), '--sd-guard', str(path)], capture_output=True)
                self.assertEqual(result.returncode, expected, result.stdout)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), original)


if __name__ == '__main__':
    unittest.main()
