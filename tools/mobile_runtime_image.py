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


def runtime_is_packaged():
    """Prove package identity instead of guessing it from the image path."""
    if os.name != 'nt':
        raise OSError('Windows interpreter required')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    query = kernel.GetCurrentPackageFamilyName
    query.argtypes = [ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
    query.restype = wintypes.LONG
    length = wintypes.UINT()
    result = query(ctypes.byref(length), None)
    if result == 15700:  # APPMODEL_ERROR_NO_PACKAGE
        return False
    if result == 122 and length.value > 0:  # ERROR_INSUFFICIENT_BUFFER
        return True
    raise OSError('Unable to determine Windows interpreter package identity')


def runtime_is_appcontainer():
    """Query the primary process token, independently of MSIX package identity."""
    if os.name != 'nt':
        raise OSError('Windows interpreter required')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    # Query our primary token, not an identification-level impersonation token.
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)) or not token.value:
        raise OSError('Unable to open Windows interpreter token for query')
    try:
        flag, length = wintypes.DWORD(), wintypes.DWORD()
        if (not advapi.GetTokenInformation(token, 29, ctypes.byref(flag), ctypes.sizeof(flag),
                                           ctypes.byref(length)) or
                length.value != ctypes.sizeof(flag) or flag.value not in (0, 1)):
            raise OSError('Unable to determine Windows interpreter AppContainer identity')
        return bool(flag.value)
    finally:
        if not kernel.CloseHandle(token):
            raise OSError('Unable to close Windows interpreter token')


if __name__ == '__main__':
    print(json.dumps({'launcher': sys.executable, 'image': runtime_image(),
                      'packaged': runtime_is_packaged(), 'appcontainer': runtime_is_appcontainer()}))
