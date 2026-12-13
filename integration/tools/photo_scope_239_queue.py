"""离线单消费者模拟：只接受显式提交的本地文件对，不发现设备或扫描目录。"""

import os
from pathlib import Path
import stat
import tempfile
from threading import Event, Lock


def _metadata(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('不接受链接或重定向路径')
    return info


def _directory_id(folder):
    if '..' in folder.parts or folder.drive.startswith('\\\\'):
        raise ValueError('需要明确的本地目录')
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) != 3:
            raise ValueError('仅接受本地固定盘')
    for parent in reversed(folder.parents):
        _metadata(parent)
    info = _metadata(folder)
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(folder)
    return info.st_dev, info.st_ino


def _open_input(path):
    info = _metadata(path)
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise ValueError('需要非空普通文件')
    return path.open('rb')


def _stamp(stream):
    info = os.fstat(stream.fileno())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _snapshot(jpeg, arw):
    with _open_input(jpeg) as source, _open_input(arw) as raw:
        pair = _stamp(source), _stamp(raw)
    if pair[0][:2] == pair[1][:2]:
        raise ValueError('JPEG 与 ARW 不能是同一文件')
    return pair


class ExportQueue:
    """调用方提供稳定、私有且已存在的工作目录；状态和队列仅保存在内存。"""

    def __init__(self, work_dir, crop, verify, *, capacity=2):
        if type(capacity) is not int or capacity < 1:
            raise ValueError('队列容量必须为正整数')
        self._work = Path(work_dir).absolute()
        self._work_id = _directory_id(self._work)
        self._crop = crop
        self._verify = verify
        self._capacity = capacity
        self._pending = {}
        self._lock = Lock()
        self._active = None
        self._idle = self._memory_ok = self._space_ok = False
        self._card_present = True

    def _ready(self):
        return self._idle and self._card_present and self._memory_ok and self._space_ok

    def _busy(self):
        self._idle = self._memory_ok = self._space_ok = False
        if self._active is not None:
            self._active.set()

    def set_state(self, *, idle=None, card_present=None, memory_ok=None, space_ok=None):
        """只更新传入的状态。拔卡丢弃旧事件，重新接入须重新提交。"""
        if any(value is not None and not isinstance(value, bool)
               for value in (idle, card_present, memory_ok, space_ok)):
            raise TypeError('状态必须为布尔值或 None')
        with self._lock:
            if card_present is not None:
                self._card_present = card_present
            if memory_ok is not None:
                self._memory_ok = memory_ok
            if space_ok is not None:
                self._space_ok = space_ok
            if idle is not None:
                self._idle = idle
            if not self._card_present:
                self._pending.clear()
                self._busy()
            elif not self._ready() and self._active is not None:
                self._active.set()

    def notify_committed(self, jpeg, arw):
        """新拍摄撤销空闲及资源许可。无卡、重复、已有目标或队满时返回 False。"""
        with self._lock:
            if not self._card_present:
                return False
            jpeg, arw = Path(jpeg).absolute(), Path(arw).absolute()
            if (jpeg.suffix.lower() not in ('.jpg', '.jpeg') or arw.suffix.lower() != '.arw' or
                    jpeg.with_suffix('') != arw.with_suffix('') or ':' in jpeg.name or ':' in arw.name):
                raise ValueError('需要同目录同名的 JPEG + ARW')
            target = self._work / (jpeg.name + '.239.jpg')
            if target in self._pending or os.path.lexists(target):
                return False
            self._busy()
            if len(self._pending) >= self._capacity:
                return False
            folder = jpeg.parent
            if (folder.is_relative_to(self._work) or self._work.is_relative_to(folder) or
                    _directory_id(folder) == self._work_id):
                raise ValueError('输入与工作目录必须独立')
            self._pending[target] = jpeg, arw, _snapshot(jpeg, arw)
            return True

    def run_one(self):
        """同步尝试一次。未放行或取消返回 None；失败出队并抛错，忙时保留队首。"""
        with self._lock:
            if not self._ready() or self._active is not None or not self._pending:
                return None
            target = next(iter(self._pending))
            jpeg, arw, expected = self._pending[target]
            cancel = self._active = Event()
        try:
            if _directory_id(self._work) != self._work_id or os.path.lexists(target):
                raise FileExistsError('工作目录已变或目标已存在')
            _directory_id(jpeg.parent)
            with tempfile.TemporaryDirectory(dir=self._work, prefix='.scope-') as staging:
                partial = Path(staging) / 'copy.partial'
                with _open_input(jpeg) as source, _open_input(arw) as raw, partial.open('x+b') as output:
                    if (_stamp(source), _stamp(raw)) != expected:
                        raise ValueError('打开时输入已变')
                    if cancel.is_set():
                        return None
                    self._crop(source, output, cancel.is_set)
                    if cancel.is_set():
                        return None
                    output.flush()
                    os.fsync(output.fileno())
                    written = _stamp(output)
                with _open_input(partial) as saved:
                    verified = _stamp(saved)
                    if verified[:3] != written[:3]:
                        raise ValueError('回读时临时文件已变')
                    self._verify(saved)
                if cancel.is_set():
                    return None
                _directory_id(jpeg.parent)
                if _snapshot(jpeg, arw) != expected or _directory_id(self._work) != self._work_id:
                    raise ValueError('导出期间输入或工作目录已变')
                with _open_input(partial) as saved:
                    if _stamp(saved) != verified:
                        raise ValueError('临时文件已变')
                with self._lock:
                    if cancel.is_set():
                        return None
                    if os.name == 'nt':
                        os.rename(partial, target)
                    else:
                        os.link(partial, target)
                    del self._pending[target]
                    self._space_ok = False
                return target
        except InterruptedError:
            if cancel.is_set():
                return None
            raise
        finally:
            with self._lock:
                if not cancel.is_set():
                    self._pending.pop(target, None)
                self._active = None
