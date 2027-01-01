"""Copies of game files (from the PCBANKS archives) and a small MBIN reader."""
from __future__ import annotations

import glob
import hashlib
import json
import shutil
import threading
import os
import struct

from . import gamepath


def banks() -> str:
    """The game's PCBANKS folder on this PC.

    Resolved through require_data, not require: reading the archives needs the data readable, not the
    (often locked, encrypted) store exe -- so the generator can read parts out of a Game Pass copy
    whose exe it can never open.
    """
    return os.path.join(gamepath.require_data(), "GAMEDATA", "PCBANKS")


# ---- keeping the game readable after the Game Pass ACL reverts ------------------------------
# The Microsoft Store / Game Pass copy can start denying reads at any launch (its folder is owned
# by the app package, not the user). os.stat() still works there, so the installed build can still
# be told apart; the files themselves cannot be opened. So while access is granted we keep a copy
# of NMS.exe in the cache and leave the extracted archive files where they are, and when reads are
# later denied we serve those instead -- but only while the build has not changed (the exe's size
# and date, by stat, must still match the copy we kept).

def cached_exe() -> str:
    """Where the mirrored copy of NMS.exe lives (made only for store copies)."""
    return os.path.join(CACHE, "NMS.exe")


def _exe_stat(path: str):
    try:
        st = os.stat(path)          # stat works even under the Game Pass ACL that blocks open()
        return [st.st_size, int(st.st_mtime)]
    except OSError:
        return None


def _live_exe() -> str:
    folder = gamepath.located()
    return os.path.join(folder, "Binaries", "NMS.exe") if folder else ""


def mirror_ok() -> bool:
    """True if the cached NMS.exe is present and still matches the installed build (by stat)."""
    want = _exe_stat(_live_exe())
    if not want or not os.path.exists(cached_exe()):
        return False
    try:
        with open(cached_exe() + ".json") as f:
            return json.load(f) == want
    except (OSError, ValueError):
        return False


def mirror_exe() -> str:
    """Keep a readable copy of NMS.exe in the cache for a store copy, so its reflection data still
    loads once the live install becomes unreadable. Copies only when the build changed; returns the
    mirror path, or "" if it was not made (not a store copy, unreadable, or the copy failed)."""
    live = _live_exe()
    want = _exe_stat(live)
    if not want or not gamepath.is_store_copy(gamepath.located()):
        return ""
    if mirror_ok():
        return cached_exe()
    try:
        os.makedirs(CACHE, exist_ok=True)
        tmp = cached_exe() + ".part"
        shutil.copyfile(live, tmp)          # opens the live exe: only reached while reads are allowed
        os.replace(tmp, cached_exe())
        tmp = cached_exe() + ".json.part"
        with open(tmp, "w") as f:
            json.dump(want, f)
        os.replace(tmp, cached_exe() + ".json")
        return cached_exe()
    except OSError:
        return ""


def readable_exe() -> str:
    """The NMS.exe this process can open, for every feature that needs the exe's code or reflection.

    Order: the live install if it reads (refreshing the mirror while it does); otherwise the kept
    mirror, but only if it still matches the installed build; otherwise raise GamePathError so the
    caller shows the clear "install is locked" or "not found" message.
    """
    live = _live_exe()
    if live and os.path.exists(live) and gamepath._can_read(live):
        mirror_exe()
        return live
    if mirror_ok():
        return cached_exe()
    folder = gamepath.located()
    if folder:
        raise gamepath.GamePathError(gamepath._denied_message(folder))
    raise gamepath.GamePathError("No Man's Sky was not found on this PC. Open Save > Game data and "
                                 "choose the folder the game is installed in (the one with "
                                 "Binaries\\NMS.exe).")


def _cache_serves(dest: str, stamp_file: str) -> bool:
    """Whether the cache in `dest` may stand in for the archives when reads are denied.

    Safe only if the build has not changed since the cache was filled: the exe mirror must still
    match the live exe by stat, and this pattern-set's stamped files must be present on disk.
    """
    if not mirror_ok():
        return False
    try:
        with open(stamp_file) as f:
            old = json.load(f)
    except (OSError, ValueError):
        return False
    files = old.get("files") or []
    return all(os.path.exists(os.path.join(dest, f)) for f in files[-1:])


def __getattr__(name):  # BANKS stays as a name, but is looked up when used
    if name == "BANKS":
        return banks()
    raise AttributeError(name)


CACHE = os.environ.get("NMS_TOOL_CACHE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gamecache")


class GameFileError(RuntimeError):
    pass


STAMP_VERSION = 3  # 2: partial extractions are no longer recorded as complete; 3: a refused write is not a complete copy either
_VERIFIED: dict = {}  # (folder, patterns) -> stamp already checked in this process
_LOCKS: dict = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(dest):
    """One lock per destination folder: two requests must not extract into it at once."""
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(os.path.abspath(dest), threading.Lock())


_EXTRACTED: dict = {}


def forget():
    """Drop what this run has worked out about the archives, as a restart would."""
    _EXTRACTED.clear()
    _VERIFIED.clear()




def extract(dest, patterns, first_pak, keep_dirs=False):
    """Copy files matching `patterns` out of the game archives into `dest`, once per game build.

    Each pattern set keeps its own stamp and list of files, so several callers can share a folder
    and a game update re-extracts only what that caller asked for.

    Checking that means listing every archive and taking the newest date among them -- a hundred
    files touched -- and the answer cannot change while the app runs, so the first answer stands
    for the rest of the run. One ship was asking the same question sixty-three times over, once
    per animation it tried.
    """
    memo = (os.path.abspath(dest), tuple(patterns), first_pak, keep_dirs)
    if memo not in _EXTRACTED:
        _EXTRACTED[memo] = _extract_checked(dest, list(patterns), first_pak, keep_dirs)
    return _EXTRACTED[memo]


def _extract_checked(dest, patterns, first_pak, keep_dirs=False):
    """extract, without the memo: see whether this folder is up to date and fill it if not."""
    patterns = list(patterns)
    stamp_file = os.path.join(dest, "_stamp_%s.json" % hashlib.sha1("|".join(patterns).encode()).hexdigest()[:12])
    try:
        pcbanks = banks()
    except gamepath.GamePathError:
        # The install is unreadable (the Game Pass ACL). If a cache from when it was readable still
        # fits the current build, serve that; otherwise there is nothing to do but report the block.
        if _cache_serves(dest, stamp_file):
            return dest
        raise
    preferred = os.path.join(pcbanks, first_pak)
    paks = sorted(glob.glob(os.path.join(pcbanks, "*.pak")))
    if not paks:
        raise GameFileError(f"No Man's Sky archives not found in {pcbanks}. "
                            "Open Save > Game data to choose the game folder.")
    # STAMP_VERSION rises when a bug made older copies untrustworthy, so they are re-extracted.
    stamp = [len(paks), max(int(os.path.getmtime(p)) for p in paks), patterns, STAMP_VERSION]
    key = (os.path.abspath(dest), stamp_file)
    if _VERIFIED.get(key) == stamp:  # already checked once in this process
        return dest
    try:
        with open(stamp_file) as f:
            old = json.load(f)
        # The stamp is written only after every file is in place (each one renamed into position),
        # so one spot check is enough to catch a cache someone deleted files from.
        if old.get("stamp") == stamp and (not old.get("files") or os.path.exists(os.path.join(dest, old["files"][-1]))):
            _VERIFIED[key] = stamp
            return dest
        for f_ in old.get("files", []):  # this caller's old copies only
            try:
                os.remove(os.path.join(dest, f_))
            except OSError:
                pass
    except (OSError, ValueError, AttributeError):
        pass
    with _lock_for(dest):
        return _extract_locked(dest, patterns, preferred, paks, stamp, stamp_file, keep_dirs)


def _extract_locked(dest, patterns, preferred, paks, stamp, stamp_file, keep_dirs):  # noqa: C901
    from hgpaktool import HGPAKFile
    os.makedirs(dest, exist_ok=True)
    try:  # another thread may have finished the same extraction while we waited
        with open(stamp_file) as f:
            old = json.load(f)
        if old.get("stamp") == stamp and (not old.get("files") or os.path.exists(os.path.join(dest, old["files"][-1]))):
            _VERIFIED[(os.path.abspath(dest), stamp_file)] = stamp
            return dest
    except (OSError, ValueError, AttributeError):
        pass
    # A game update can move a file to another archive, so keep looking until every
    # pattern has produced something (the named archive is only a shortcut).
    todo, files, broke = list(patterns), [], []
    for pak in ([preferred] if os.path.exists(preferred) else []) + [p for p in paks if p != preferred]:
        if not todo:
            break
        got = set()
        try:
            with HGPAKFile(pak) as f:
                for name, blob in f.extract(filters=todo):
                    rel = os.path.join(*(name.split("/") if keep_dirs else [os.path.basename(name)]))
                    out = os.path.join(dest, rel)
                    try:
                        os.makedirs(os.path.dirname(out), exist_ok=True)
                        tmp = f"{out}.part"  # write then rename: a reader never sees half a file
                        with open(tmp, "wb") as fh:
                            fh.write(blob)
                        os.replace(tmp, out)
                    except OSError as e:
                        # Windows answers a path that is too long with the error of a missing file,
                        # so this is a copy that did not happen, not an archive without the file.
                        broke.append(f"{name}: could not be written ({e.strerror or type(e).__name__})")
                        continue
                    files.append(rel)
                    got.update(p for p in todo if _matches(p, name))
        except FileNotFoundError:
            continue  # an exact path this archive does not hold
        except Exception as e:
            # Reading stopped part way -- usually the game being updated underneath us. Keep what
            # the other archives give, but remember, so this half-done copy is not stamped as good.
            broke.append(f"{os.path.basename(pak)}: {type(e).__name__}")
            continue
        # A wildcard can match files spread over several archives (the sentinel ship's parts live
        # apart from the rest), so only an exact name is finished once it is found.
        todo = [p for p in todo if p not in got or "*" in p or "?" in p]
    if not files:
        raise GameFileError(f"{', '.join(patterns)} not found in the game archives. "
                            "If No Man's Sky was just updated, use 'Re-read game files'.")
    if broke:
        raise GameFileError("the game archives could not be read to the end (" + "; ".join(broke[:3]) + "). "
                            "If No Man's Sky is updating or running, wait for it to finish and try again. "
                            "A file that could not be written usually means the tool's folder path is too long.")
    tmp = stamp_file + ".part"
    with open(tmp, "w") as f:
        json.dump({"stamp": stamp, "files": files, "missing": todo}, f)
    os.replace(tmp, stamp_file)  # the stamp appears only once every file is in place
    _VERIFIED[(os.path.abspath(dest), stamp_file)] = stamp
    return dest


def _matches(pattern, name):
    import fnmatch
    return fnmatch.fnmatch(name.lower(), pattern.lower())


def read(path):
    with open(path, "rb") as f:
        return f.read()


def i32(b, o):
    return struct.unpack_from("<i", b, o)[0]


def f32(b, o):
    return struct.unpack_from("<f", b, o)[0]


def cstr(b, o, n):
    return b[o:o + n].split(b"\0", 1)[0].decode("ascii", "replace")


def array(b, o):
    """MBIN list/string header at o -> (absolute data offset, count)."""
    off, n = struct.unpack_from("<qi", b, o)
    return o + off, n


def vstr(b, o, encoding="ascii"):
    start, n = array(b, o)
    return b[start:start + n].split(b"\0", 1)[0].decode(encoding, "replace") if n else ""
