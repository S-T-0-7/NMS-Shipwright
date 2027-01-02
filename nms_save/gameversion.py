"""Which build of No Man's Sky the copied game data came from.

Everything the tool reads out of the game (code addresses, item tables, meshes, scan results)
is cached. A game update makes some of that stale, so each cache is tied to the build it came
from: extracted files carry the archive's size and date, and the caches derived from them are
thrown away when the game's exe changes. Call check() before using cached game data.
"""
from __future__ import annotations

import functools
import json
import os
import shutil

from .gamemeta import exe_path
from . import gamefiles
from .gamefiles import CACHE, banks

BUILD_FILE = os.path.join(CACHE, "build.json")
DERIVED = ("models", "scan", "icons")  # rebuilt from game files, with no stamp of their own
# What a re-read of the game files leaves alone: the player's own work (saved designs and Game Pass
# save backups), the settings (including the game folder), and the copies of the game data that a
# locked install cannot rebuild for itself. Everything else in the cache folder is extracted game
# files, which the next use reads again.
KEEP_ON_REREAD = ("build.json", "settings.json", "designs", "wgs_backups", "filepack.zip", "gamepack.json")


class GameDataError(RuntimeError):
    """The game files could not be read the way this version of the tool expects."""


def build_id() -> dict:
    """Identity of the installed game: the exe's size and date, plus the archive folder's."""
    exe = exe_path()
    try:
        st = os.stat(exe)
    except OSError as e:
        raise GameDataError("No Man's Sky was not found on this PC. Open Save > Game data and choose "
                           "the folder the game is installed in.") from e
    paks = 0
    try:  # banks() raises (not just OSError) when the store copy denies reads -- then exe stat is all we have
        paks = sum(1 for f in os.scandir(banks()) if f.name.lower().endswith(".pak"))
    except Exception:
        pass
    return {"exe": [st.st_size, int(st.st_mtime)], "paks": paks}


def stored_id():
    try:
        with open(BUILD_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


@functools.lru_cache(maxsize=1)
def check() -> dict:
    """Note the installed build and drop caches left over from an older one.

    Returns {"build", "changed", "first_run"}. Cached per process: call refresh() to force it.
    """
    now, old = build_id(), stored_id()
    # The exe's size+date is the build; the pak count is only a secondary signal and reads as 0 when
    # a store copy denies reads, so keying "changed" on the exe keeps a denied launch from wrongly
    # wiping caches that still fit the installed build.
    changed = old is not None and old.get("exe") != now.get("exe")
    if changed:
        for name in DERIVED:
            shutil.rmtree(os.path.join(CACHE, name), ignore_errors=True)
    if old is None or changed:
        os.makedirs(CACHE, exist_ok=True)
        tmp = BUILD_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(now, f)
        os.replace(tmp, BUILD_FILE)
    return {"build": now, "changed": changed, "first_run": old is None}


def drop_extracted(folder: str) -> None:
    """Delete the extracted game files in `folder`; KEEP_ON_REREAD stays, user's work included."""
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        if name in KEEP_ON_REREAD:
            continue
        path = os.path.join(folder, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.remove(path)


def refresh(everything: bool = False) -> dict:
    """Re-check the build; with everything=True also drop the extracted copies of game files,
    so the next use reads them from the game again (slower, but fixes a half-updated cache)."""
    check.cache_clear()
    if everything:
        drop_extracted(CACHE)
        gamefiles.forget()      # also the extract() memo, or the files just deleted are not read again
        _clear_memory()
    return check()


def _clear_memory():
    """Forget anything this process parsed from the old game files."""
    from . import gamemeta, items, quests
    for mod, names in ((gamemeta, ("exe_meta",)), (items, ("catalogue",)),
                       (quests, ("strings", "missions", "_layouts"))):
        for n in names:
            fn = getattr(mod, n, None)
            if hasattr(fn, "cache_clear"):
                fn.cache_clear()
    try:
        from . import extras
        for n in ("word_groups", "recipes", "shop_specials"):
            getattr(extras, n).cache_clear()
    except Exception:  # extras is optional for the core save features
        pass
    try:
        from nms_procgen import corvette_parts, model3d, textures
        for mod in (corvette_parts, model3d, textures):
            for n in dir(mod):
                fn = getattr(mod, n)
                if hasattr(fn, "cache_clear"):
                    fn.cache_clear()
    except Exception:
        pass
