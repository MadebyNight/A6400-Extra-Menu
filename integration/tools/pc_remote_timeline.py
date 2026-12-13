"""Observe one local Imaging Edge output folder, never a camera or card."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import time


def snapshot(folder):
    files = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            if Path(entry.name).suffix.lower() not in ('.jpg', '.jpeg', '.arw'):
                continue
            try:
                metadata = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(metadata.st_mode) and not getattr(metadata, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                files[entry.name] = (metadata.st_size, metadata.st_mtime_ns, metadata.st_ino)
    return files


class Timeline:
    def __init__(self, baseline):
        self.previous = baseline
        self.pending = {}

    def poll(self, current, elapsed_ms):
        events = []
        for name in sorted(self.previous.keys() - current.keys()):
            self.pending.pop(name, None)
            events.append({'event': 'disappeared', 'name': name})
        for name, metadata in sorted(current.items()):
            if metadata != self.previous.get(name):
                event = 'changed' if name in self.previous else 'appeared'
                self.pending[name] = elapsed_ms
            elif name in self.pending and metadata[0] and elapsed_ms - self.pending[name] >= 1000:
                event = 'size-and-mtime-stable-1s'
                self.pending.pop(name)
            else:
                continue
            events.append({'event': event, 'name': name, 'bytes': metadata[0]})
        self.previous = current
        return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='Local PC output folder, NOT the camera or a memory card')
    parser.add_argument('--seconds', type=int, default=120)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 3600:
        parser.error('--seconds must be 1..3600')
    folder = args.folder.absolute()
    if os.name == 'nt':
        import ctypes
        if folder.drive.startswith('\\\\') or ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) != 3:
            parser.error('A fixed local PC volume is required')
    for path in (*reversed(folder.parents), folder):
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            parser.error('Linked folders are not allowed')
    timeline = Timeline(snapshot(folder))
    start = time.monotonic_ns()

    def emit(event):
        print(json.dumps({'utc': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                          'elapsed_ms': (time.monotonic_ns() - start) // 1000000, **event}), flush=True)

    emit({'event': 'start', 'baseline_files': len(timeline.previous)})
    try:
        while (time.monotonic_ns() - start) < args.seconds * 1000000000:
            time.sleep(0.1)
            for event in timeline.poll(snapshot(folder), (time.monotonic_ns() - start) // 1000000):
                emit(event)
    except KeyboardInterrupt:
        emit({'event': 'interrupted'})
    except OSError as error:
        emit({'event': 'folder-unavailable', 'errno': error.errno})
        return 1
    emit({'event': 'end', 'unstable_files': len(timeline.pending)})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
