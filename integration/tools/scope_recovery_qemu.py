"""Persistent virtual-flash recovery checks. Does not access a physical camera."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time


def run(args):
    if args.out_dir.exists():
        raise ValueError('Choose a new report directory')
    args.out_dir.mkdir(parents=True)
    sys.path.insert(0, str(args.bionz_root))
    from tools.research import qemu_packaged_runner as packaged
    rear, _ = packaged.load_frontends()
    spec = importlib.util.spec_from_file_location('recovery_deployer', args.package / 'tools/pmca_deploy_v3_clite.py')
    deployer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(deployer)
    manifest, boot, bundle, _, extras = deployer.read_package(args.package / 'local-boot-package')
    if extras:
        raise ValueError('This fixture expects no extra persistent files')
    report = {'camera_accessed': False, 'hardware_verified': False, 'result': 'error',
              'package_id': manifest['package_id'], 'boots': []}
    packaged.DEFAULT_ULOGIO = args.data_dir / 'ulogio.bin'
    os.environ['CAIF_CAPTURE_SYNC'] = '1'
    original_env = packaged.build_wbi_env
    original_qmp = rear.Qmp.__init__
    boot_card = False
    try:
        with tempfile.TemporaryDirectory(prefix='scope-recovery-') as directory:
            root = Path(directory)
            stage = root / 'stage'
            stage.mkdir()
            files = [(boot, 'BOOT.SH'), (bundle, 'BUNDLE.TAR'),
                     (args.package / 'a6400-autoexec.so', 'HOOK.SO')]
            if args.kernel:
                from PIL import Image
                image = stage / 'IMAGE.JPG'
                Image.new('RGB', (160, 120), (60, 90, 150)).save(image, quality=90, subsampling=1)
                files.extend([(args.kernel, 'KERNEL.ELF'), (image, 'IMAGE.JPG')])
            for path, name in files:
                if path != stage / name:
                    shutil.copyfile(path, stage / name)
            sd = root / 'sd.img'
            packaged.create_sdhc_fat32_image(sd, size_gib=4)

            def environment(**kwargs):
                env = original_env(**kwargs)
                env['PERSIST_EMMC_OVERLAY'] = str(root / 'persistent.qcow2')
                if not (root / 'persistent.qcow2').exists():
                    env['SETTING_FILES'] = ' '.join(str(stage / name) + ':' + name for _, name in files)
                # Insert the card through the existing QMP client before the CPU starts.
                env['QEMU_EXTRA'] = env.get('QEMU_EXTRA', '') + ' -S'
                return env

            def connect(qmp, path, process):
                original_qmp(qmp, path, process)
                if boot_card:
                    drives = [d for d in qmp.command('query-block') if d.get('device') == packaged.SD_DRIVE]
                    qmp.command('blockdev-insert-medium', id=drives[0]['qdev'],
                                **{'node-name': packaged.SD_NODE})
                qmp.command('cont')

            packaged.build_wbi_env, rear.Qmp.__init__ = environment, connect

            def boot_guest(tag, card, action):
                nonlocal boot_card
                boot_card = card
                where = root / tag
                entry = {'tag': tag, 'card_at_power_on': card}
                report['boots'].append(entry)
                try:
                    with packaged.PackagedSession(where, args.data_dir, sd_image=sd, timeout_s=120) as session:
                        def command(text):
                            output = session.sh(text + '; echo __RECOVERY_RC=$?')
                            match = re.search(r'__RECOVERY_RC=(\d+)', output)
                            if not match or match[1] != '0':
                                raise RuntimeError(text + '\n' + output[-1200:])
                            return output

                        entry['liveview'] = session.wait_liveview(120)
                        command('dmesg -n 1')
                        deadline = time.monotonic() + 90
                        while tag != 'install' and time.monotonic() < deadline:
                            text = session.sh('cat /tmp_bt/a6400-film-boot.log 2>/dev/null')
                            if any(token in text for token in ('BOOT_OK', 'BOOT_FAIL', 'MLV2_SKIP', 'GUARD_TRIPPED')):
                                break
                            if tag in ('disabled', 'rolled-back'):
                                break
                            time.sleep(1)
                        entry['startup_log'] = session.sh('cat /tmp_bt/a6400-film-boot.log 2>/dev/null')
                        entry['preload'] = session.sh('cat /etc/ld.so.preload 2>/dev/null')
                        action(session, command, entry)
                        png, _ = session.screendump(tag)
                        shutil.copyfile(png, args.out_dir / (tag + '.png'))
                finally:
                    for name in ('driver.log', 'serial.log'):
                        if (where / name).exists():
                            shutil.copyfile(where / name, args.out_dir / (tag + '-' + name))
                    (args.out_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n')

            def install(session, command, entry):
                command('busybox mount -t tmpfs -o size=8192k tmpfs /tmp_bt')
                command('busybox mkdir -p /tmp_bt/v3c_up')
                for src, dst in (('BOOT.SH', 'new-autoexec.sh'), ('BUNDLE.TAR', 'new-boot.tar'),
                                 ('HOOK.SO', 'new-autoexec.so')):
                    command(f'busybox cp /setting/{src} /tmp_bt/v3c_up/{dst}')
                # Execute the actual packaged installer steps through the guest shell.
                entry['install_steps'] = []
                for step in deployer.build_install_steps(True, []):
                    entry['install_steps'].append({'command': step, 'output': command(step)})
                command('busybox cmp /setting/BOOT.SH /tmp/autoexec.sh')
                command('busybox cmp /setting/BUNDLE.TAR /tmp/a6400-film-boot-v15.tar')
                command('busybox cmp /setting/HOOK.SO /etc/a6400-autoexec.so')
                command('test -f /tmp/disable_hook')
                command('busybox rm -f /tmp/disable_hook && busybox sync')
                if args.kernel:
                    command('busybox cp /setting/KERNEL.ELF /tmp_bt/kernel.elf && busybox chmod 700 /tmp_bt/kernel.elf')
                    entry['kernel'] = []
                    for budget in (999, 0, 1, 2):
                        result = command(f'/tmp_bt/kernel.elf /setting/IMAGE.JPG {budget}')
                        if 'KERNEL_OK' not in result:
                            raise RuntimeError('Kernel validation did not complete')
                        entry['kernel'].append(result)

            def no_card(session, command, entry):
                if 'MLV2_SKIP reason=sd_guard code=11' not in entry['startup_log']:
                    raise RuntimeError('Persistent cold boot did not skip without a card')
                command('test ! -e /tmp_bt/mods/PhotoScope239.mod')

            def killswitch(session, command, entry):
                if 'MLV2_SKIP reason=sd_guard code=10' not in entry['startup_log']:
                    raise RuntimeError('SD killswitch did not prevent loading')
                command('test ! -e /tmp_bt/mods/PhotoScope239.mod')
                command('echo damaged >> /tmp/a6400-film-boot-v15.tar && busybox sync')

            def corrupt_bundle(session, command, entry):
                if 'BOOT_FAIL stage=bundle_sha_mismatch' not in entry['startup_log']:
                    raise RuntimeError('Corrupt persistent bundle was not rejected')
                command('test ! -e /tmp_bt/mods/PhotoScope239.mod')
                command('busybox cp /setting/BUNDLE.TAR /tmp/a6400-film-boot-v15.tar && busybox sync')

            def enabled(session, command, entry):
                if 'TAB7_MLV2_BOOT_OK' not in entry['startup_log']:
                    raise RuntimeError('Persistent cold boot did not finish loading')
                command('test -f /tmp_bt/mods/PhotoScope239.mod')
                session.press('menu', settle=0)
                time.sleep(4)
                entry['loader'] = command('cat /tmp_bt/mods/mod_loader.log')
                entry['photo_default_off'] = 'enabled' not in session.sh('cat /tmp_bt/mods/photo_scope_239.log 2>/dev/null')
                if not entry['photo_default_off']:
                    raise RuntimeError('Photo module enabled itself after persistent boot')
                command(': > /tmp/disable_hook && busybox sync')

            def disabled(session, command, entry):
                command('test -f /tmp/disable_hook && test ! -e /tmp_bt/mods/PhotoScope239.mod')
                entry['rollback_steps'] = []
                for step in deployer.build_rollback_steps():
                    entry['rollback_steps'].append({'command': step, 'output': command(step)})

            def rolled_back(session, command, entry):
                command('test ! -e /etc/ld.so.preload && test ! -e /etc/a6400-autoexec.so')
                command('test ! -e /tmp/autoexec.sh && test ! -e /tmp/a6400-film-boot-v15.tar')
                command('test ! -e /tmp_bt/mods/PhotoScope239.mod')

            boot_guest('install', False, install)
            boot_guest('no-card', False, no_card)
            with sd.open('rb') as stream:
                partition = struct.unpack_from('<I', stream.read(512), 454)[0] * 512
            marker = root / 'A6400_OFF.txt'
            marker.write_text('Offline recovery test\n')
            subprocess.run(['mcopy', '-i', f'{sd}@@{partition}', str(marker), '::/A6400_OFF.txt'], check=True)
            boot_guest('killswitch', True, killswitch)
            subprocess.run(['mdel', '-i', f'{sd}@@{partition}', '::/A6400_OFF.txt'], check=True)
            boot_guest('corrupt-bundle', True, corrupt_bundle)
            boot_guest('enabled', True, enabled)
            boot_guest('disabled', True, disabled)
            boot_guest('rolled-back', True, rolled_back)
            report['result'] = 'passed'
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
    finally:
        packaged.build_wbi_env, rear.Qmp.__init__ = original_env, original_qmp
        (args.out_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'result': report['result'], 'error': report.get('error'), 'boots': len(report['boots'])}))
    return 0 if report['result'] == 'passed' else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--bionz-root', type=Path, default=Path('/opt/bionz'))
    parser.add_argument('--kernel', type=Path)
    raise SystemExit(run(parser.parse_args()))
