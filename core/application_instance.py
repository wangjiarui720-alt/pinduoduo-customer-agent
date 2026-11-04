"""Process-only startup gate; safe to import before Qt and database services."""
import ctypes
import os

_mutex_handle = None
_result = None


def ensure_single_instance():
    global _mutex_handle, _result
    if _result is not None:
        return _result
    if os.name != "nt":
        _result = True
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        ctypes.set_last_error(0)
        _mutex_handle = kernel32.CreateMutexW(None, False, "Global\\VutideCustomerAgentSingleInstance_v2")
        # Preserve the ordinary app's behavior when Windows cannot create it.
        _result = True if not _mutex_handle else ctypes.get_last_error() != 183
    except Exception:
        _result = True
    return _result
