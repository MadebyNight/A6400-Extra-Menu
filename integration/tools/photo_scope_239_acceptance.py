"""Build or verify pinned, default-off photo acceptance packages."""

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import struct
import tarfile
import zipfile


BASE_SHA = 'b58fe9254c561414666ac9514b26c527758e089f8aa63c56a3c1344865eeb319'
REVIEW_SHA = 'faaf88e7219c6ab4b4eb6c506499cdb628fdf5fa8456ccf972d2d4e598fa7d64'
GUIDES_SHA = 'eba5262f5f3e2a7fd16917162f20d5c4f7116934cf39ee78a729d6e0834a8056'
MOVIE_SHA = '58f9cf8c7874501e4c04fbce0b60dbb087f1ad4d4be52ca55e4f0501080ac90c'
MOVIE = 'MovieScope235.mod'
COMBO = 'A6400-457-PhotoGuides-MovieScope-Controlled'
COPY_TITLE = 'A6400-461-PhotoScope239-Copy-Controlled'
COPY_REVIEW_SHA = '6064c77bf811c1ea1016df62f78720b5c3b9ebf71889dd36e5ac6c0eb7c7fe94'
COPY_BUNDLE_SHA = '70f26e335c67d07f6a9960d19eea78f441e33b0756dbb4d83610d091c0b8b61e'
CORE = 'core.bin'
MODES = {
    'guides': ('A', '36efbe73236b3a37aaf0db27b39f04ce65043c94b48bf033a72a107440f80fa4'),
    'parse': ('B', 'bf2ea4d7e691a029221c90168aeff43f8c3913c910b837e5bf9eb55872f37be3'),
}
PHOTO = 'PhotoScope239.mod'
BOOT = 'local-boot-package/bootstrap-local.sh'
BUNDLE = 'local-boot-package/persistent/a6400-film-boot-v15.tar'
MANIFEST = 'local-boot-package/manifest.json'
NOTE = '00-候选状态与使用方法.txt'
SUMS = 'SHA256SUMS.txt'
REQUIRED = {NOTE, BOOT, BUNDLE, MANIFEST, 'tools/pmca_deploy_v3_clite.py', 'a6400_win_deploy.exe',
            'a6400-autoexec.so', 'hook-stub.bin', 'libusb0.dll', 'wdi-simple.exe',
            '一鍵回滾還原原廠.bat', '一鍵還原預設讀卡機.bat'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_archive(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f'Unexpected input digest: {path.name}')
    return zipfile.ZipFile(io.BytesIO(data))


def check_module(mode, data):
    if mode not in MODES:
        raise ValueError('Only A/guides and B/parse are eligible')
    if digest(data) != MODES[mode][1]:
        raise ValueError(f'Unapproved {mode} module digest')
    targets = [0x15ad5058, 0x15ac0f4a]
    if mode == 'parse':
        targets.insert(0, 0x075c14a4)
    if (struct.unpack_from('<3I', data) != (0x444f4d53, 2, 4) or
            data[12:44].split(b'\0')[0] != '照片 2.39:1'.encode() or
            struct.unpack_from('<I', data, 52)[0] != 4096 or
            struct.unpack_from('<I', data, 64)[0] != len(targets) or
            [struct.unpack_from('<I', data, 68 + index * 40)[0] for index in range(len(targets))] != targets or
            f'diag-{mode}\n'.encode() not in data or
            any(token in data for token in (b'jpeg-cropped', b'/proc/self/pagemap', b'photo239-443.once'))):
        raise ValueError('Diagnostic identity, flags or hooks differ')


def replace_boot(boot, old_hash, old_size, new_hash, new_size):
    for before, after, count in ((f'BUNDLE_SHA={old_hash}\n', f'BUNDLE_SHA={new_hash}\n', 1),
                                 (f'BUNDLE_BYTES={old_size}\n', f'BUNDLE_BYTES={new_size}\n', 1),
                                 (f'package={old_hash[:16]} ', f'package={new_hash[:16]} ', 2)):
        if boot.count(before.encode()) != count:
            raise ValueError('Unexpected bootstrap identity or layout')
        boot = boot.replace(before.encode(), after.encode())
    if old_hash[:16].encode() in boot:
        raise ValueError('Stale package ID')
    return boot


def prepare(base, review, mode):
    if mode not in MODES:
        raise ValueError('Only A/guides and B/parse are eligible')
    with checked_archive(review, REVIEW_SHA) as archive:
        module = archive.read(f'{mode}/PhotoScope239.{mode}.smod-test')
    check_module(mode, module)
    with checked_archive(base, BASE_SHA) as archive:
        files = {name.split('/', 1)[1]: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files[MANIFEST])
    old_hash = digest(files[BUNDLE])
    old_size = len(files[BUNDLE])
    entries = {entry['dest']: entry for entry in manifest['artifacts']}
    if (len(entries) != 25 or len(manifest['artifacts']) != 25 or PHOTO not in entries or
            'MovieScope235.mod' in entries or manifest['extra_persistent_files'] or
            manifest['package_id'] != '5abc870c2e2926b7' or old_hash != manifest['boot_tar_sha256'] or
            old_size != manifest['boot_tar_bytes'] or digest(files[BOOT]) != manifest['bootstrap_sha256']):
        raise ValueError('Unexpected 438 photo base')
    output = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(files[BUNDLE]), mode='r:gz') as original, \
            tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as target:
        if sorted(original.getnames()) != sorted(entries):
            raise ValueError('Unexpected boot inventory')
        for member in original:
            payload = original.extractfile(member).read()
            entry = entries[member.name]
            if digest(payload) != entry['sha256'] or member.mode != entry['mode'] or member.size != entry['size']:
                raise ValueError('Invalid boot member')
            if member.name == PHOTO:
                payload = module
                member.size = len(module)
                entry.update(size=len(module), sha256=digest(module))
            target.addfile(member, io.BytesIO(payload))
    files[BUNDLE] = gzip.compress(output.getvalue(), compresslevel=9, mtime=0)
    new_hash = digest(files[BUNDLE])
    size = len(files[BUNDLE])
    files[BOOT] = replace_boot(files[BOOT], old_hash, old_size, new_hash, size)
    label = MODES[mode][0]
    manifest.update(package_id=new_hash[:16], edition=f'PhotoScope239-Diagnostic-444-{label}-{mode}',
                    target_firmware='ILCE-6400 FW 2.00 (2019 / 8.2.5.7)', base_boot_tar_sha256=old_hash,
                    boot_tar_sha256=new_hash, boot_tar_bytes=size, bootstrap_sha256=digest(files[BOOT]),
                    diagnostic_mode=mode, hardware_verified=False)
    manifest['base_built_utc'] = manifest.pop('built_utc')
    files[MANIFEST] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    description = '仅显示，无照片写入挂钩' if mode == 'guides' else '仅解析，不裁切；必须先通过 A 并另行确认'
    files[NOTE] = (f'444 受控诊断 {label} / {mode}：{description}。包 ID {new_hash[:16]}。\r\n'
                   '仅 ILCE-6400 FW 2.00（2019 / 8.2.5.7）。未真机验收。不是正式包。\r\n'
                   '禁止自行运行安装器。先备份当前卡与机身启动文件，核验身份、电量、空间和回滚条件。\r\n'
                   '安装后独立回读通过才解除保护。屏幕名称相同，不能据此识别版本。\r\n'
                   '默认关闭；原厂 L、16:9、普通单张 RAW+JPEG，开关均应保存原比例 6000×3376 与 ARW。\r\n'
                   '异常即停，保留卡和现场，不反复试拍、修复或格式化。黑幕不代表解析成功。\r\n'
                   '写入灯熄灭并正常关机后无卡启动可跳过加载；回滚依赖 USB 服务可用，不恢复丢失的照片。\r\n').encode('utf-8-sig')
    if not REQUIRED.issubset(files):
        raise ValueError('Missing candidate or recovery file')
    files = {name: files[name] for name in REQUIRED}
    files[SUMS] = ''.join(f'{digest(data)}  {name}\n' for name, data in sorted(files.items())).encode()
    return files


def prepare_guides_combo(base, movie):
    if digest(movie) != MOVIE_SHA:
        raise ValueError('Unapproved movie module digest')
    with checked_archive(base, GUIDES_SHA) as archive:
        files = {name.split('/', 1)[1]: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files[MANIFEST])
    old_hash = digest(files[BUNDLE])
    entries = {entry['dest']: entry for entry in manifest['artifacts']}
    if (set(files) != REQUIRED | {SUMS} or manifest['package_id'] != '7817c2f5c288c090' or
            old_hash != manifest['boot_tar_sha256'] or old_hash[:16] != manifest['package_id'] or
            manifest['diagnostic_mode'] != 'guides' or manifest['extra_persistent_files'] or
            len(entries) != 25 or len(manifest['artifacts']) != 25 or PHOTO not in entries or MOVIE in entries):
        raise ValueError('Expected the unchanged 444 A guides package')
    output = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(files[BUNDLE]), mode='r:gz') as original, \
            tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as target:
        if sorted(original.getnames()) != sorted(entries):
            raise ValueError('Unexpected guides inventory')
        for member in original:
            payload = original.extractfile(member).read()
            if digest(payload) != entries[member.name]['sha256']:
                raise ValueError('Invalid guides member')
            if member.name == PHOTO:
                check_module('guides', payload)
            target.addfile(member, io.BytesIO(payload))
        companion = tarfile.TarInfo(MOVIE)
        companion.size = len(movie)
        companion.mtime = original.getmember(PHOTO).mtime
        target.addfile(companion, io.BytesIO(movie))
    manifest['artifacts'].append(dict(dest=MOVIE, size=len(movie), mode=companion.mode, role='mod_2019', sha256=MOVIE_SHA))
    compressed = bytearray(gzip.compress(output.getvalue(), compresslevel=9, mtime=0))
    compressed[9] = 3
    files[BUNDLE] = bytes(compressed)
    new_hash = digest(files[BUNDLE])
    if new_hash[:16] != 'd92a4d5ae7baf9c5':
        raise ValueError('Rebuilt 457 boot bundle differs from the tested candidate')
    boot = replace_boot(files[BOOT], old_hash, manifest['boot_tar_bytes'], new_hash, len(files[BUNDLE]))
    anchor = b'    "$BB" cp "$STAGE/PhotoScope239.mod" "$RAM/mods/PhotoScope239.mod" || fail stage_PhotoScope239\n'
    if boot.count(anchor) != 1 or MOVIE.encode() in boot:
        raise ValueError('Unexpected 2019 staging layout')
    files[BOOT] = boot.replace(anchor, anchor + anchor.replace(b'PhotoScope239', b'MovieScope235'))
    manifest.update(package_id=new_hash[:16], edition='PhotoGuides239-MovieScope235-457',
                    base_boot_tar_sha256=old_hash, boot_tar_sha256=new_hash, boot_tar_bytes=len(files[BUNDLE]),
                    bootstrap_sha256=digest(files[BOOT]), hardware_verified=False)
    files[MANIFEST] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    files[NOTE] = (f'457 照片＋视频构图辅助，包 ID {new_hash[:16]}。仅 ILCE-6400 FW 2.00（2019 / 8.2.5.7）。\r\n'
                   '仅供受控验收。组合版未真机验证，不是正式版，不要自行运行安装器。\r\n'
                   '照片：超宽幅默认关闭，开启只显示 2.39:1 黑幕，不解析或裁切 JPEG，不修改 RAW。\r\n'
                   '视频：视频宽银幕首次关闭，可选 2.35:1 参考线、黑幕、关闭，保留已保存选择。视频不裁切。\r\n'
                   '使用前需单独授权，备份卡片和机身启动文件，确认空间、电量、禁用与回滚条件。\r\n'
                   '菜单同名不能区分旧版。须独立回读核对包 ID 和模块，异常即停，不复拍或格式化。\r\n'
                   '写入结束、正常关机后无卡启动可跳过加载；回滚依赖 USB 服务，不恢复丢失的照片。\r\n').encode('utf-8-sig')
    files[SUMS] = ''.join(f'{digest(files[name])}  {name}\n' for name in sorted(REQUIRED)).encode()
    return files


def prepare_copy(base, review):
    with checked_archive(base, GUIDES_SHA) as archive:
        files = {name.split('/', 1)[1]: archive.read(name) for name in archive.namelist()}
    with checked_archive(review, COPY_REVIEW_SHA) as archive:
        fixture = json.loads(archive.read('copy10-menu3/report.json'))['fixture']
        boots = json.loads(archive.read('copy10-boots/report.json'))
        updates = {CORE: archive.read('build-copy10/loader/core.bin'),
                   PHOTO: archive.read('build-copy10/PhotoScope239.copy.smod-test')}
        unchanged = {'mlv2.req': archive.read('build-copy10/loader/mlv2.req'),
                     'mlv2_guard_compact.elf': archive.read('build-copy10/loader/mlv2_guard_arm')}
    if (fixture['source_sha256'] != GUIDES_SHA or fixture['boot_tar_sha256'] != COPY_BUNDLE_SHA or
            fixture['changed'] != {name: digest(data) for name, data in updates.items()} or
            boots['result'] != 'passed' or boots['package_id'] != COPY_BUNDLE_SHA[:16] or
            boots['photo_sha256'] != digest(updates[PHOTO]) or not boots['boots'][4]['photo_default_off'] or
            struct.unpack_from('<3I', updates[PHOTO]) != (0x444f4d53, 2, 4) or
            struct.unpack_from('<I', updates[PHOTO], 64)[0] != 10 or b'diag-copy\n' not in updates[PHOTO]):
        raise ValueError('Expected the boot-tested copy10 module and matching core')
    manifest = json.loads(files[MANIFEST])
    entries = {entry['dest']: entry for entry in manifest['artifacts']}
    old_hash = digest(files[BUNDLE])
    if (set(files) != REQUIRED | {SUMS} or manifest['package_id'] != '7817c2f5c288c090' or
            manifest['diagnostic_mode'] != 'guides' or manifest['extra_persistent_files'] or
            len(entries) != 25 or MOVIE in entries or old_hash != manifest['boot_tar_sha256']):
        raise ValueError('Expected the unmodified 444 A package')
    output = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(files[BUNDLE]), mode='r:gz') as original, \
            tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as target:
        if sorted(original.getnames()) != sorted(entries):
            raise ValueError('Unexpected A inventory')
        for member in original:
            entry = entries[member.name]
            data = original.extractfile(member).read()
            if (member.mode != entry['mode'] or digest(data) != entry['sha256'] or
                    data != unchanged.get(member.name, data)):
                raise ValueError(f'Unexpected A component: {member.name}')
            if member.name in updates:
                data = updates[member.name]
                member.size = len(data)
                entry.update(size=len(data), sha256=digest(data))
            target.addfile(member, io.BytesIO(data))
    compressed = bytearray(gzip.compress(output.getvalue(), compresslevel=9, mtime=0))
    compressed[9] = 3
    files[BUNDLE] = bytes(compressed)
    if digest(files[BUNDLE]) != COPY_BUNDLE_SHA or len(files[BUNDLE]) != fixture['boot_tar_bytes']:
        raise ValueError('Boot bundle differs from the tested copy10 bytes')
    files[BOOT] = replace_boot(files[BOOT], old_hash, manifest['boot_tar_bytes'], COPY_BUNDLE_SHA, len(compressed))
    manifest.update(package_id=COPY_BUNDLE_SHA[:16], edition=COPY_TITLE, diagnostic_mode='copy',
                    base_boot_tar_sha256=old_hash, boot_tar_sha256=COPY_BUNDLE_SHA, boot_tar_bytes=len(compressed),
                    bootstrap_sha256=digest(files[BOOT]), hardware_verified=False)
    files[MANIFEST] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    files[NOTE] = (f'461 照片 2.39:1 拍后另存 / copy10，包 ID {COPY_BUNDLE_SHA[:16]}。受控真机首测，未实拍验收。\r\n'
                   '仅限已核实的 ILCE-6400 FW 2.00（2019 / 8.2.5.7）。非视频组合包，不用于正式拍摄。\r\n'
                   '完整解压。a6400_win_deploy.exe 是会写机身的安装器，不是检查工具。未核对前不要运行。\r\n'
                   '安装前须确认备份、供电、空间、启动保护、驱动恢复和 444 A 回退条件。不可单换模块。\r\n'
                   '安装后独立回读四项，核对新包 ID 后再解除保护、正常冷启动。菜单同名不能辨认版本。\r\n'
                   '首测仅用已备份的测试卡。L、16:9、sRGB、横拍、单张，先关后开各一张 JPEG。\r\n'
                   '原厂播放键看原图；开启后另存 6000×2512 至 SCOPE239 同名子目录，Mods 的副本回放查看。\r\n'
                   '写卡灯灭不代表副本已完成。等另存状态和回放确认再拍下一张。仅构图或未另存不算通过。\r\n'
                   'JPEG 验证成功再试单张 RAW+JPEG，原件及同名 ARW 均须保留。纯 RAW 不另存，不测连续纯 RAW。\r\n'
                   '遇黑屏、重启、漏片、卡滞或修复提示立即停测。不要强制断电、写入中拔卡、格式化或反复试拍。\r\n'
                   '可正常关机后无卡启动跳过加载。回原厂不等于恢复 A；恢复 A 用原 7817c2f5c288c090 包。\r\n'
                   '恢复依赖相机服务可用，无法挽回丢片。\r\n').encode('utf-8-sig')
    files[SUMS] = ''.join(f'{digest(files[name])}  {name}\n' for name in sorted(REQUIRED)).encode()
    return files


def write_candidate(destination, title, files):
    with zipfile.ZipFile(destination / (title + '.zip'), 'x') as bundle:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(f'{title}/{name}', (2026, 12, 12, 0, 0, 0))
            entry.create_system = 0
            bundle.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def verify_candidate(destination, title, expected):
    path = destination / (title + '.zip')
    with zipfile.ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted(f'{title}/{name}' for name in expected):
            raise ValueError('Candidate package inventory differs')
        for name, data in expected.items():
            if archive.read(f'{title}/{name}') != data:
                raise ValueError(f'Mismatched candidate file: {name}')
    return json.loads(expected[MANIFEST])['package_id'], digest(path.read_bytes())


def build(base, review, destination):
    destination.mkdir(parents=True, exist_ok=False)
    for mode, (label, _) in MODES.items():
        files = prepare(base, review, mode)
        title = f'A6400-444-{label}-{mode}-Controlled'
        write_candidate(destination, title, files)


def verify(base, review, destination):
    for mode, (label, _) in MODES.items():
        title = f'A6400-444-{label}-{mode}-Controlled'
        print(label, *verify_candidate(destination, title, prepare(base, review, mode)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('review', type=Path, help='443 review ZIP, 460 review ZIP for --copy, or movie module for --guides-combo')
    parser.add_argument('destination', type=Path)
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument('--guides-combo', action='store_true', help='Add only the pinned movie module to the 444 A ZIP')
    variant.add_argument('--copy', action='store_true', help='Use only the tested 460 core and photo module with 444 A')
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    if args.guides_combo or args.copy:
        title = COPY_TITLE if args.copy else COMBO
        files = prepare_copy(args.base, args.review) if args.copy else prepare_guides_combo(args.base, args.review.read_bytes())
        if not args.verify_only:
            args.destination.mkdir(parents=True, exist_ok=False)
            write_candidate(args.destination, title, files)
        print(title, *verify_candidate(args.destination, title, files))
    else:
        if not args.verify_only:
            build(args.base, args.review, args.destination)
        verify(args.base, args.review, args.destination)
