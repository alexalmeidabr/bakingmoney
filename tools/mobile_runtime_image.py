"""Print the actual Windows interpreter image, without loading BakingMoney.

Run with the selected launcher using -I -S, so site packages, .pth files and
the app environment cannot add startup work to this read-only setup probe.
sys.executable alone is insufficient: Windows venv redirectors retain that
launcher path while the process hosting the listener uses the base Python exe.
"""
import ctypes
from ctypes import wintypes
import json
import os
import sys


def runtime_image():
    if os.name != 'nt':
        raise OSError('Windows interpreter required')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetModuleFileNameW.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    length = kernel.GetModuleFileNameW(None, buffer, len(buffer))
    if not length or length >= len(buffer):
        raise OSError('Unable to resolve Windows interpreter image')
    return buffer.value


if __name__ == '__main__':
    print(json.dumps({'launcher': sys.executable, 'image': runtime_image()}))
