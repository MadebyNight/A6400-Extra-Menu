"""从电脑上的横拍 JPEG 导出 2.39:1 副本，不改原文件。"""

import argparse
import ctypes
import io
import os
from pathlib import Path
import stat
import struct
import sys

from PIL import Image, ImageChops


class CropResult(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in
                ('length', 'source_width', 'source_height', 'left', 'top', 'width', 'height')]


def load_codec():
    path = Path(__file__).resolve().with_suffix('.dll' if os.name == 'nt' else '.so')
    crop = ctypes.CDLL(str(path)).photo_scope_239_lossless
    crop.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                     ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(CropResult)]
    crop.restype = ctypes.c_int
    return crop


def single_image(data, original):
    exif = Image.Exif()
    for tag in (0x010F, 0x0110, 0x0132):
        if tag in original:
            exif[tag] = original[tag]
    exif[0x0112] = 1
    details = original.get_ifd(0x8769) if 0x8769 in original else {}
    selected = (0x829A, 0x829D, 0x8827, 0x9003, 0x9004, 0x9204, 0x920A, 0xA001, 0xA434)
    exif[0x8769] = {tag: details[tag] for tag in selected if tag in details} | {0xA002: 6000, 0xA003: 2512}
    metadata = exif.tobytes()
    output = bytearray(b'\xff\xd8\xff\xe1' + struct.pack('>H', len(metadata) + 2) + metadata)
    position = 2
    while position + 4 <= len(data) and data[position] == 255:
        marker = data[position + 1]
        length = struct.unpack_from('>H', data, position + 2)[0]
        end = position + 2 + length
        if length < 2 or end > len(data):
            break
        if marker == 0xDA:
            return bytes(output) + data[position:]
        profile = marker == 0xE2 and data.startswith(b'ICC_PROFILE\0', position + 4)
        if marker < 0xE0 or marker == 0xEE or profile:
            output.extend(data[position:end])
        position = end
    raise ValueError('JPEG 头不完整')


def crop_jpeg(source, crop):
    if not source.startswith(b'\xff\xd8') or len(source) > 64 * 1024 * 1024:
        raise ValueError('不是支持的 JPEG 或文件超过 64 MiB')
    with Image.open(io.BytesIO(source)) as image:
        if image.format not in ('JPEG', 'MPO') or image.size not in ((6000, 3376), (6000, 4000)):
            raise ValueError('仅支持 6000×3376 或 6000×4000 的横拍 JPEG')
        original = image.getexif()
        if original.get(0x0112, 1) != 1 or image.mode != 'RGB':
            raise ValueError('不支持旋转、镜像或非 RGB 图像')
        image.load()
        target = ctypes.create_string_buffer(len(source) + 4096)
        result = CropResult()
        if not crop(source, len(source), 0, target, len(target), 8, ctypes.byref(result)):
            raise ValueError('不支持此 JPEG 编码或码流不完整')
        top = (image.height - 2512) // 2
        if ((result.source_width, result.source_height) != image.size or
                (result.left, result.top, result.width, result.height) != (0, top, 6000, 2512)):
            raise ValueError('无法按 JPEG 块边界精确居中')
        output = single_image(target[:result.length], original)
        with Image.open(io.BytesIO(output)) as saved:
            saved.load()
            dimensions = saved.getexif().get_ifd(0x8769)
            if (saved.format != 'JPEG' or saved.size != (6000, 2512) or
                    (dimensions.get(0xA002), dimensions.get(0xA003)) != saved.size):
                raise ValueError('导出尺寸或 EXIF 校验失败')
            for start in range(2, 2510, 256):
                end = min(2510, start + 256)
                expected = image.crop((0, start + top, 6000, end + top))
                if ImageChops.difference(expected, saved.crop((0, start, 6000, end))).getbbox():
                    raise ValueError('裁切内部像素校验失败')
        return output


def is_link(path):
    return path.is_symlink() or bool(getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def save_verified(path, output):
    partial = path.with_suffix('.partial')
    with partial.open('xb') as stream:
        if stream.write(output) != len(output):
            raise OSError('输出写入不完整')
        stream.flush()
        os.fsync(stream.fileno())
    if partial.read_bytes() != output:
        raise OSError('输出回读校验失败')
    if path.exists() or path.is_symlink():
        raise FileExistsError('目标文件已存在，不覆盖')
    partial.rename(path)


def export_folder(folder, crop):
    folder = folder.absolute()
    if os.name == 'nt' and (folder.drive.startswith('\\\\') or ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) != 3):
        raise ValueError('请先复制到电脑本地固定磁盘，不要选择相机、存储卡或网络盘')
    if any(is_link(path) for path in (*reversed(folder.parents), folder)) or not folder.is_dir():
        raise ValueError('请选择实际文件夹，不支持链接或重定向目录')
    photos = sorted(path for path in folder.iterdir() if path.suffix.lower() in ('.jpg', '.jpeg') and
                    not is_link(path) and path.is_file())
    if not photos:
        raise ValueError('此文件夹内没有 JPEG；不搜索子目录')
    destination = folder / 'Scope239'
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('Scope239 已存在，请先把上次的输出目录改名，原文件未改动')
    destination.mkdir()
    errors = []
    for photo in photos:
        try:
            with photo.open('rb') as stream:
                data = stream.read(64 * 1024 * 1024 + 1)
            save_verified(destination / (photo.name + '.239.jpg'), crop_jpeg(data, crop))
        except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError) as error:
            errors.append(f'{photo.name}：{error}')
    message = f'已导出 {len(photos) - len(errors)} 张，失败 {len(errors)} 张。\n{destination}'
    if errors:
        (destination / '未成功导出.txt').write_text('\n'.join(errors), encoding='utf-8-sig')
        message += '\n请查看“未成功导出.txt”，不要使用 .partial 文件。'
    return message, len(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', type=Path, help='本地固定磁盘中的照片文件夹')
    folder = parser.parse_args().folder
    dialog = folder is None
    if dialog:
        from tkinter import Tk, filedialog, messagebox
        window = Tk()
        window.withdraw()
        selected = filedialog.askdirectory(title='选择电脑上的 JPEG 副本目录（不要选相机或存储卡）', mustexist=True)
        if not selected:
            return 0
        folder = Path(selected)
    try:
        message, errors = export_folder(folder, load_codec())
    except (ValueError, OSError) as error:
        message, errors = str(error), 1
    if dialog:
        show = messagebox.showwarning if errors else messagebox.showinfo
        show('2.39:1 照片导出', message)
    else:
        print(message)
    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())
