"""Offline adapter for a single queue consumer. The C kernel receives no filenames."""

import ctypes
import hashlib
import os
from pathlib import Path


BLOCK = 8192
CHUNK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)


class StreamCodec:
    def __init__(self, library):
        module = ctypes.CDLL(str(Path(library).resolve(strict=True)))
        self._stream = module.photo_scope_239_stream
        self._stream.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, CHUNK, CHUNK, ctypes.c_void_p]
        self._stream.restype = ctypes.c_int
        self.scratch_bytes = module.photo_scope_239_stream_bytes()
        if not 0 < self.scratch_bytes <= 28 * 1024:
            raise ValueError('Unexpected codec workspace')
        self._workspace = ctypes.create_string_buffer(self.scratch_bytes)
        self._receipt = None

    def crop(self, source, output, should_cancel):
        self._receipt = None
        size = os.fstat(source.fileno()).st_size
        if not 4 <= size <= 64 * 1024 * 1024 or source.tell() or output.tell():
            raise ValueError('Expected a fresh source and output, input size 4 bytes to 64 MiB')
        digest = hashlib.sha256()
        failure = None

        def transfer(address, length, writing):
            nonlocal failure
            try:
                if should_cancel():
                    raise InterruptedError('Export cancelled')
                if not 0 < length <= BLOCK:
                    raise ValueError('Unexpected codec block size')
                block = memoryview((ctypes.c_ubyte * length).from_address(address)).cast('B')
                if writing:
                    if output.write(block.toreadonly()) != length:
                        raise OSError('Short JPEG write')
                    digest.update(block)
                    return length
                received = source.readinto(block)
                if not received or not 0 < received <= length:
                    raise OSError('Incomplete JPEG read')
                return received
            except BaseException as error:
                failure = error
                return -1

        read = CHUNK(lambda context, address, length: transfer(address, length, False))
        write = CHUNK(lambda context, address, length: transfer(address, length, True))
        result = self._stream(self._workspace, self.scratch_bytes, size, read, write, None)
        if failure is not None:
            raise failure
        if result <= 0 or result != output.tell() or source.tell() != size:
            raise ValueError(f'JPEG stream rejected: {result}')
        self._receipt = result, digest.digest(), should_cancel

    def verify(self, saved):
        receipt, self._receipt = self._receipt, None
        if receipt is None or saved.tell():
            raise ValueError('No pending export to verify')
        size, expected, should_cancel = receipt
        digest = hashlib.sha256()
        while True:
            if should_cancel():
                raise InterruptedError('Readback cancelled')
            block = saved.read(BLOCK)
            if not block:
                break
            digest.update(block)
        if saved.tell() != size or digest.digest() != expected:
            raise ValueError('Export readback mismatch')
