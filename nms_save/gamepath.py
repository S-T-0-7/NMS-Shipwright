"""Where No Man's Sky is installed on this machine.

Works on Windows and on Linux (where the game runs through Steam Play / Proton -- the files are the
same Windows build either way). Looked for in this order: the NMS_DIR environment variable, the
folder the user picked in the app (kept in settings.json next to the cache), then Steam (including
extra library drives), and on Windows also GOG and the Microsoft Store. Nothing here is specific to
one machine or one copy of the game.
"""
from __future__ import annotations

import functools
import glob
import json
import os
import re

WINDOWS = os.name == "nt"
SETTINGS_DIR = os.environ.get("NMS_TOOL_CACHE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gamecache")
SETTINGS = os.path.join(SETTINGS_DIR, "settings.json")
DEFAULT_STEAM = r"C:\Program Files (x86)\Steam"
APP_ID = "275850"  # No Man's Sky on Steam


class GamePathError(RuntimeError):
    pass


def _child(folder: str, name: str) -> str:
    """A child path, matched case-insensitively -- a Linux install's folders may differ in case."""
    direct = os.path.join(folder, name)
    if os.path.exists(direct):
        return direct
    try:
        low = name.lower()
        for entry in os.listdir(folder):
            if entry.lower() == low:
                return os.path.join(folder, entry)
    except OSError:
        pass
    return direct


def _can_read(path: str) -> bool:
    """Whether this process can actually read `path`, not merely stat it.

    On the Microsoft Store / Game Pass copy the game lives under a folder Windows owns, where a
    file's attributes are visible through the parent but reading the file itself is denied by its
    ACL. os.path.exists() and os.stat() pass there; an actual open() is the only honest check.
    """
    try:
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


def game_access(folder: str) -> str:
    """Classify `folder`: "ok" (a usable install), "denied" (the game is there but unreadable),
    or "no" (not an install)."""
    if not folder:
        return "no"
    nms = _child(_child(folder, "Binaries"), "NMS.exe")
    banks = _child(_child(folder, "GAMEDATA"), "PCBANKS")
    if not (os.path.exists(nms) and os.path.isdir(banks)):
        return "no"
    if not _can_read(nms):
        return "denied"
    try:                        # listing PCBANKS is denied under the same ACLs
        with os.scandir(banks) as it:
            for _ in it:
                break
    except OSError:
        return "denied"
    return "ok"


def data_access(folder: str) -> str:
    """Like game_access, but asks only whether the PCBANKS *archives* are readable -- the data the
    generator needs to build a ship and read back its seed.

    On a Microsoft Store / Game Pass copy the main executable is encrypted and read-locked while the
    archive files beside it are not, so a copy can be useless for the exe-driven features (colours,
    textures, 3D models, system gen) yet perfectly able to read parts out of the paks. "ok" means a
    .pak here opened; "denied" means the archives are present but Windows refused them; "no" means
    this is not an install.
    """
    if not folder:
        return "no"
    nms = _child(_child(folder, "Binaries"), "NMS.exe")
    banks = _child(_child(folder, "GAMEDATA"), "PCBANKS")
    if not (os.path.exists(nms) and os.path.isdir(banks)):  # stat works even under the store ACL
        return "no"
    try:
        with os.scandir(banks) as it:
            pak = next((e.path for e in it if e.name.lower().endswith(".pak")), None)
    except OSError:
        return "denied"
    if pak is None:
        return "no"             # a PCBANKS with no archives is not a usable install
    return "ok" if _can_read(pak) else "denied"


def looks_like_game(folder: str) -> bool:
    """True if `folder` is a No Man's Sky install this tool can actually read."""
    return game_access(folder) == "ok"


def _settings() -> dict:
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def saved_dir() -> str:
    return _settings().get("nms_dir", "")


def _candidate_installs(folder: str):
    """The folders worth testing when the user points near, but not exactly at, the install."""
    yield folder
    if not folder or not os.path.isdir(folder):
        return
    yield _child(folder, "Content")                        # Game Pass
    yield os.path.dirname(folder)                           # picked Binaries or GAMEDATA
    yield _child(_child(folder, "No Man's Sky"), "Content")
    yield _child(folder, "No Man's Sky")                    # picked the library folder
    try:  # any other single child, for a renamed copy
        for e in sorted(os.listdir(folder))[:40]:
            yield os.path.join(folder, e)
    except OSError:
        pass


def nearby_install(folder: str) -> str:
    """The real install at or beside `folder`, or "" -- the picker is one level out a lot.

    Game Pass keeps the game in a Content folder inside "No Man's Sky", so the folder with the
    game's name in it is not the install; a file-picker set to Binaries or GAMEDATA leaves you
    one level too deep; and steamapps/common holds the install as a child.
    """
    for cand in _candidate_installs(folder):
        if cand and looks_like_game(cand):
            return os.path.abspath(cand)
    return ""


def _blocked_install(folder: str) -> str:
    """A nearby install the game is in but Windows won't let this app read, or "" if none."""
    for cand in _candidate_installs(folder):
        if cand and game_access(cand) == "denied":
            return os.path.abspath(cand)
    return ""


def _denied_message(blocked: str) -> str:
    """What to tell the user when the game is found but Windows denies reading it.

    The Game Pass / Microsoft Store copy lives under a folder whose ACL is tied to the app
    package, not the user, so open() is refused. Taking ownership is NOT a safe fix: taking
    ownership of Program Files\\WindowsApps is known to stop Game Pass games from launching, and
    on these folders the Security tab's Edit is itself denied until you do, so the advice has to
    steer clear of it. A Game Pass copy on another drive is locked the same way -- relocating it
    does not help -- so where reading is denied we point at the Steam or GOG copy, which never is.
    """
    base = (f"No Man's Sky is in {blocked}, but Windows is blocking this app from reading it. "
            "This is normal for the Microsoft Store / Game Pass copy, whose folder Windows locks "
            "to the game itself, not your account. ")
    if "WINDOWSAPPS" in blocked.upper():
        return base + ("That copy is inside the protected Program Files\\WindowsApps folder, which "
                       "cannot be opened up safely -- do not take ownership of WindowsApps, it is "
                       "known to stop Game Pass games from launching. To use this tool, install No "
                       "Man's Sky through Steam or GOG, which need no permission changes.")
    return base + ("You can try giving your Windows account Read access to that folder -- right-"
                   "click it > Properties > Security > Edit > Add, enter your user name, tick Read "
                   "& execute, OK -- then point the tool at it again. If Edit is itself blocked, "
                   "this copy is locked the same way the WindowsApps one is; do not take ownership "
                   "of it (that can break Game Pass games), and use the Steam or GOG copy instead, "
                   "which never needs this.")


def save_dir(folder: str) -> str:
    """Remember the folder the user picked. Raises if it is not a usable game install."""
    folder = os.path.abspath(os.path.expandvars(os.path.expanduser(folder or "")))
    found = nearby_install(folder)
    blocked = "" if found else _blocked_install(folder)
    if found:
        folder = found
    elif blocked:
        raise GamePathError(_denied_message(blocked))
    else:
        raise GamePathError(f"{folder} is not a No Man's Sky folder, and neither is anything just "
                            "inside or above it: a game folder has Binaries/NMS.exe and "
                            "GAMEDATA/PCBANKS in it. On Game Pass that is the Content folder "
                            "inside No Man's Sky.")
    remember("nms_dir", folder)
    find.cache_clear()
    return folder


def _write_settings(data: dict) -> None:
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    tmp = SETTINGS + ".part"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, SETTINGS)


def setting(name: str, default=None):
    """One preference out of settings.json, or `default` if it was never set."""
    return _settings().get(name, default)


def remember(name: str, value) -> None:
    """Keep a preference in settings.json. It lives beside the cache, never in the save folder
    or the game folder, so nothing the tool writes can be mistaken for the game's own files."""
    data = _settings()
    data[name] = value
    _write_settings(data)


def _drives() -> list:
    """Drive roots that exist, so a game on something other than C: is still found."""
    return [f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(f"{c}:\\")]


def _gaming_root_folder(raw: bytes, drive: str) -> str:
    """The games folder a drive's .GamingRoot marker points to, or "" if the blob is not one.

    The Xbox app drops a .GamingRoot file at the root of every drive it installs Game Pass titles
    to. It is a small blob: the tag "RGBX", a version word, then the folder on that drive it uses,
    as a UTF-16 string. The default is XboxGames, but the user can pick another name -- which is the
    custom spot (e.g. H:\\MS programs) that the fixed XboxGames/Games guesses miss.
    """
    if raw[:4] != b"RGBX":
        return ""
    try:
        name = raw[8:].decode("utf-16-le", "ignore").split("\x00", 1)[0].strip()
    except Exception:
        return ""
    if not name:
        return ""
    name = name.replace("/", "\\").rstrip("\\")
    if os.path.splitdrive(name)[0] or name.startswith("\\"):
        return name                       # already a full path, not a drive-relative name
    return os.path.join(drive, name)


def _gaming_roots(drives=None):
    """Game Pass install folders on this PC, read from each drive's .GamingRoot marker."""
    for drive in (drives if drives is not None else _drives()):
        try:
            with open(os.path.join(drive, ".GamingRoot"), "rb") as f:
                raw = f.read(512)
        except OSError:
            continue
        folder = _gaming_root_folder(raw, drive)
        if folder:
            yield folder


def _reg(root, key, value):
    try:
        import winreg
        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, value)[0]
    except OSError:
        return None


def _steam_roots() -> list:
    """Base Steam install folders to look in (one on Windows, the usual spots on Linux)."""
    if WINDOWS:
        import winreg
        steam = _reg(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath") \
            or _reg(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath") or DEFAULT_STEAM
        return [steam.replace("/", "\\")]
    home = os.path.expanduser("~")
    cands = [os.path.join(home, ".steam", "steam"), os.path.join(home, ".steam", "root"),
             os.path.join(home, ".local", "share", "Steam"),
             os.path.join(home, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam")]
    return [c for c in cands if os.path.isdir(c)]


def steam_libraries() -> list:
    """Every Steam library folder, including ones on other drives."""
    libs = []
    for steam in _steam_roots():
        libs.append(steam)
        for vdf in (os.path.join(steam, "steamapps", "libraryfolders.vdf"),
                    os.path.join(steam, "config", "libraryfolders.vdf")):
            try:  # the vdf lists the other library drives; a plain text scan is enough
                with open(vdf, encoding="utf-8", errors="replace") as f:
                    libs += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s*"([^"]+)"', f.read())]
            except OSError:
                pass
    seen, out = set(), []
    for lib in libs:
        if lib and lib not in seen:
            seen.add(lib)
            out.append(lib)
    return out


def _candidates():
    yield os.environ.get("NMS_DIR", "")
    yield saved_dir()
    for lib in steam_libraries():
        yield os.path.join(lib, "steamapps", "common", "No Man's Sky")
    if not WINDOWS:
        return
    import winreg
    # GOG keeps one registry key per game
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GOG.com\Games")):
        try:
            with winreg.OpenKey(root, key) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    sub = winreg.EnumKey(k, i)
                    name = _reg(root, f"{key}\\{sub}", "gameName") or ""
                    if "no man" in name.lower():
                        yield _reg(root, f"{key}\\{sub}", "path") or ""
        except OSError:
            pass
    yield _reg(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Hello Games\No Man's Sky", "InstallDir")
    # Game Pass on a custom drive/folder: the drive's .GamingRoot names where it actually went.
    for gaming_root in _gaming_roots():
        yield _child(_child(gaming_root, "No Man's Sky"), "Content")
    # Microsoft Store / Game Pass, and the usual manual spots
    for pattern in (os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "WindowsApps",
                                 "HelloGames.NoMansSky_*", "*"),
                    *[os.path.join(d, p) for d in _drives()
                      for p in (os.path.join("XboxGames", "No Man's Sky", "Content"),
                                os.path.join("Games", "No Man's Sky"))]):
        for hit in glob.glob(pattern):
            yield hit


@functools.lru_cache(maxsize=1)
def find() -> str:
    """The game folder, or "" if this PC does not seem to have it."""
    for folder in _candidates():
        if looks_like_game(folder):
            return os.path.abspath(folder)
    return ""


def find_data() -> str:
    """The game folder whose PCBANKS archives this app can read, or "".

    A superset of find(): it also accepts a Game Pass copy whose data is readable even though its
    encrypted exe is not, so the generator can still read parts and seeds from it. Not cached -- the
    expensive half (find) is, and the extra sweep only runs on a copy with an unreadable exe.
    """
    direct = find()
    if direct:
        return direct
    for folder in _candidates():
        if data_access(folder) == "ok":
            return os.path.abspath(folder)
    return ""


def _blocked_auto() -> str:
    """An auto-detected install the game is in but Windows won't let this app read, or "".

    Only reached when nothing readable was found, so it is cheap and keeps "found but blocked"
    (a Game Pass copy in the usual XboxGames spot) from being reported as "not found".
    """
    for folder in _candidates():
        if folder and game_access(folder) == "denied":
            return os.path.abspath(folder)
    return ""


def is_store_copy(folder: str) -> bool:
    """True if `folder` is a Microsoft Store / Game Pass install -- the kind Windows can lock.

    These are the only copies worth mirroring the exe for; Steam and GOG are always readable, so
    they are spared the extra 90 MB. A copy is a store one if it sits under WindowsApps or an
    XboxGames folder, or under a games root some drive's .GamingRoot points at (a custom location).
    """
    if not folder:
        return False
    norm = os.path.normcase(os.path.abspath(folder))
    if "windowsapps" in norm or (os.sep + "xboxgames" + os.sep) in norm + os.sep:
        return True
    for root in _gaming_roots():
        if norm.startswith(os.path.normcase(os.path.abspath(root)) + os.sep):
            return True
    return False


def located() -> str:
    """The install dir if we can point at it at all -- readable *or* read-denied -- else "".

    find() only returns a readable install; this also returns a Game Pass copy whose files Windows
    blocks, because os.stat() still works there. That lets the build be checked and the exe mirrored
    from a copy made while access was granted, so the tool keeps working after the ACL reverts.
    """
    return find() or _blocked_auto()


def require() -> str:
    folder = find()
    if folder:
        return folder
    blocked = _blocked_auto()
    if blocked:
        raise GamePathError(_denied_message(blocked))
    where = "Binaries/NMS.exe" if not WINDOWS else "Binaries\\NMS.exe"
    raise GamePathError("No Man's Sky was not found on this PC. Open Save > Game data and "
                        f"choose the folder the game is installed in (the one with {where}).")


def require_data() -> str:
    """Like require(), but needs only the PCBANKS archives readable, not NMS.exe.

    The generator reads parts out of the paks and never touches the (often locked, encrypted) store
    executable, so this lets a Game Pass copy build ships and read seeds while the exe-driven
    features stay blocked with their own clear message.
    """
    folder = find_data()
    if folder:
        return folder
    blocked = _blocked_auto()
    if blocked:
        raise GamePathError(_denied_message(blocked))
    where = "Binaries/NMS.exe" if not WINDOWS else "Binaries\\NMS.exe"
    raise GamePathError("No Man's Sky was not found on this PC. Open Save > Game data and "
                        f"choose the folder the game is installed in (the one with {where}).")
