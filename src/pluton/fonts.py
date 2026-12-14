"""Load the bundled Roboto fonts for tkinter, without installing anything system-wide.

Call register_bundled_fonts() ONCE, before tk.Tk() is created. Returns True if Roboto is usable.
  Linux   : fontconfig FcConfigAppFontAddFile (fonts live only for this process; Tk's Xft sees them)
  Windows : GDI AddFontResourceExW with FR_PRIVATE
  macOS   : CoreText CTFontManagerRegisterFontsForURL (process scope)
Anything that fails is ignored; the GUI then falls back to a system font.
"""
from __future__ import annotations

import sys
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"


def _files() -> list[Path]:
    return sorted(FONT_DIR.glob("*.ttf"))


def _linux(files) -> bool:
    import ctypes
    import ctypes.util
    name = ctypes.util.find_library("fontconfig") or "libfontconfig.so.1"
    fc = ctypes.CDLL(name)
    fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    fc.FcConfigAppFontAddFile.restype = ctypes.c_int
    return any(fc.FcConfigAppFontAddFile(None, str(f).encode()) for f in files)


def _windows(files) -> bool:
    import ctypes
    add = ctypes.windll.gdi32.AddFontResourceExW  # type: ignore[attr-defined]
    return any(add(str(f), 0x10, 0) for f in files)  # 0x10 = FR_PRIVATE


def _macos(files) -> bool:
    import ctypes
    import ctypes.util
    cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
    ct = ctypes.CDLL(ctypes.util.find_library("CoreText"))
    cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                                           ctypes.c_long, ctypes.c_bool]
    ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
    ct.CTFontManagerRegisterFontsForURL.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    ok = False
    for f in files:
        b = str(f).encode()
        url = cf.CFURLCreateFromFileSystemRepresentation(None, b, len(b), False)
        ok = bool(ct.CTFontManagerRegisterFontsForURL(url, 1, None)) or ok  # 1 = process scope
    return ok


def register_bundled_fonts() -> bool:
    files = _files()
    if not files:
        return False
    try:
        if sys.platform.startswith("win"):
            return _windows(files)
        if sys.platform == "darwin":
            return _macos(files)
        return _linux(files)
    except Exception:
        return False
