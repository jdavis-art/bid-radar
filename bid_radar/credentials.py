"""Stored sign-in for sources that can log in by themselves.

The password never appears in config, logs, error messages or the repository. Lookup order:

1. Environment: <PREFIX>_USERNAME and <PREFIX>_PASSWORD (for example BIDNET_USERNAME).
2. Windows Credential Manager: a generic credential named by the source's `credential_target`.
   It is encrypted for the signed-in Windows user. Store it with `bid-radar login <source>`.

On other systems only the environment is read."""
from __future__ import annotations

import os
import sys

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


def _api():
    """advapi32 with the credential calls typed. Windows only."""
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    lib = ctypes.WinDLL("advapi32", use_last_error=True)
    pcred = ctypes.POINTER(CREDENTIAL)
    lib.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pcred)]
    lib.CredReadW.restype = wintypes.BOOL
    lib.CredWriteW.argtypes = [pcred, wintypes.DWORD]
    lib.CredWriteW.restype = wintypes.BOOL
    lib.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    lib.CredDeleteW.restype = wintypes.BOOL
    lib.CredFree.argtypes = [ctypes.c_void_p]
    lib.CredFree.restype = None
    return ctypes, lib, CREDENTIAL, pcred


def read_credential(target: str) -> tuple[str, str] | None:
    """(username, password) from Windows Credential Manager, or None when there is none."""
    if sys.platform != "win32" or not target:
        return None
    ctypes, lib, _, pcred = _api()
    ptr = pcred()
    if not lib.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
        return None
    try:
        cred = ptr.contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return (cred.UserName or "", blob.decode("utf-16-le"))
    finally:
        lib.CredFree(ptr)


def write_credential(target: str, username: str, password: str) -> None:
    if sys.platform != "win32":
        raise OSError("Credential Manager is Windows only; set the environment variables instead")
    ctypes, lib, CREDENTIAL, _ = _api()
    blob = password.encode("utf-16-le")
    buf = ctypes.create_string_buffer(blob, len(blob))
    cred = CREDENTIAL()
    cred.Type = _CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.Comment = "bid-radar sign-in"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
    cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = username
    if not lib.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(f"could not store the sign-in for {target} (Windows error {ctypes.get_last_error()})")


def delete_credential(target: str) -> bool:
    """True when a stored sign-in was removed, False when there was none."""
    if sys.platform != "win32":
        return False
    ctypes, lib, _, _ = _api()
    if lib.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
        return True
    if ctypes.get_last_error() == _ERROR_NOT_FOUND:
        return False
    raise OSError(f"could not remove the sign-in for {target} (Windows error {ctypes.get_last_error()})")


def get_login(env_prefix: str, target: str) -> tuple[str, str] | None:
    """The sign-in for a source, or None when none is stored."""
    user = os.environ.get(f"{env_prefix}_USERNAME")
    password = os.environ.get(f"{env_prefix}_PASSWORD")
    if user and password:
        return (user, password)
    found = read_credential(target)
    if found and found[0] and found[1]:
        return found
    return None
