"""API keys for cloud providers, encrypted with Windows DPAPI (CryptProtectData, bound to your Windows account).

Keys never go into settings.json, project files, browser storage, logs or API responses: the interface only learns whether a key
is set. A copied secrets folder is useless on another account or PC, because only this Windows user can decrypt it.
"""
import ctypes
import re
from ctypes import wintypes

from .. import config as C

DIR = C.DATA_ROOT / "secrets"
_ENTROPY = b"GodsEye.aimanager.v1"
_NAME = re.compile(r"^[a-z0-9_.-]{1,64}$")


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _in(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


_crypt = ctypes.windll.crypt32
_crypt.CryptProtectData.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                                    wintypes.DWORD, ctypes.POINTER(_Blob)]
_crypt.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.POINTER(_Blob)]
_free = ctypes.windll.kernel32.LocalFree
_free.argtypes = [ctypes.c_void_p]
UI_FORBIDDEN = 0x1


def _protect(data: bytes) -> bytes:
    inb, _k1 = _in(data)
    ent, _k2 = _in(_ENTROPY)
    out = _Blob()
    if not _crypt.CryptProtectData(ctypes.byref(inb), "God's Eye API key", ctypes.byref(ent), None, None, UI_FORBIDDEN, ctypes.byref(out)):
        raise OSError(f"Windows could not encrypt the key (error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _free(out.pbData)


def _unprotect(data: bytes) -> bytes:
    inb, _k1 = _in(data)
    ent, _k2 = _in(_ENTROPY)
    out = _Blob()
    if not _crypt.CryptUnprotectData(ctypes.byref(inb), None, ctypes.byref(ent), None, None, UI_FORBIDDEN, ctypes.byref(out)):
        raise OSError(f"Windows could not decrypt the key (error {ctypes.GetLastError()}); it was saved by another Windows account or PC")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _free(out.pbData)


def _path(name: str):
    if not _NAME.match(name):
        raise ValueError("bad secret name")
    return DIR / f"{name}.bin"


def save(name: str, value: str):
    value = (value or "").strip()
    if not value:
        raise ValueError("empty key")
    DIR.mkdir(parents=True, exist_ok=True)
    p = _path(name)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(_protect(value.encode("utf-8")))
    tmp.replace(p)


def get(name: str) -> str | None:
    p = _path(name)
    if not p.is_file():
        return None
    return _unprotect(p.read_bytes()).decode("utf-8")


def has(name: str) -> bool:
    return _path(name).is_file()


def delete(name: str) -> bool:
    p = _path(name)
    if p.is_file():
        p.unlink()
        return True
    return False
