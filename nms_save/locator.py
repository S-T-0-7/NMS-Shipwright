"""Find No Man's Sky save files on this machine (Windows, or Linux via Steam Play / Proton)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from glob import glob

WINDOWS = os.name == "nt"
APP_ID = "275850"
# Under Proton the save lives inside the game's compatibility prefix.
_PROTON_SUFFIX = os.path.join("steamapps", "compatdata", APP_ID, "pfx", "drive_c", "users",
                              "steamuser", "AppData", "Roaming", "HelloGames", "NMS")
DEFAULT_ROOT = os.path.expandvars(r"%APPDATA%\HelloGames\NMS") if WINDOWS \
    else os.path.expanduser("~/.local/share/HelloGames/NMS")


def save_roots() -> list[str]:
    """Every folder that might hold save*.hg files, newest-install-first."""
    env = os.environ.get("NMS_SAVE_DIR")
    roots = [env] if env else []
    if WINDOWS:
        roots.append(os.path.expandvars(r"%APPDATA%\HelloGames\NMS"))
    else:
        from nms_save import gamepath
        for lib in gamepath.steam_libraries():
            roots.append(os.path.join(lib, _PROTON_SUFFIX))
        roots.append(os.path.expanduser("~/.local/share/HelloGames/NMS"))  # just in case
    seen, out = set(), []
    for r in roots:
        if r and r not in seen and os.path.isdir(r):
            seen.add(r)
            out.append(r)
    return out


@dataclass
class SaveFile:
    path: str
    profile: str  # the save folder name, e.g. "st_<steam id>" or "DefaultUser"
    slot_name: str  # "save.hg", "save2.hg", ...
    mtime: float
    size: int

    @property
    def index(self) -> int:
        """0 for save.hg, 1 for save2.hg, ... (-1 if the name is unusual)."""
        num = self.slot_name[4:-3]
        return 0 if num == "" else int(num) - 1 if num.isdigit() else -1

    @property
    def slot(self) -> int:
        """In-game save slot (1-based): save.hg + save2.hg are slot 1, save3 + save4 slot 2, ..."""
        return self.index // 2 + 1 if self.index >= 0 else 0

    @property
    def kind(self) -> str:
        """Each slot keeps an autosave (odd file) and a manual save (even file)."""
        return "Autosave" if self.index % 2 == 0 else "Manual save"


def find_saves(root: str | None = None) -> list[SaveFile]:
    """List every save*.hg (not accountdata/manifest) file, newest first.

    With no `root`, scans every likely location for this OS (Proton prefixes on Linux).
    """
    roots = [root] if root else save_roots()
    results = []
    seen = set()
    if not root and WINDOWS:          # Xbox app / Game Pass keeps saves in the WGS container store
        from nms_save import wgs
        for w in wgs.list_saves():
            results.append(SaveFile(path=w["handle"], profile=w["profile"], slot_name=w["name"],
                                    mtime=w["mtime"], size=w["size"]))
    for base in roots:
        for path in glob(os.path.join(base, "*", "save*.hg")):
            if path in seen:
                continue
            seen.add(path)
            slot_name = os.path.basename(path)
            if slot_name.startswith("mf_"):
                continue  # manifest sidecar, not a save
            profile = os.path.basename(os.path.dirname(path))
            stat = os.stat(path)
            results.append(SaveFile(path=path, profile=profile, slot_name=slot_name,
                                    mtime=stat.st_mtime, size=stat.st_size))

    results.sort(key=lambda s: s.mtime, reverse=True)
    return results


def diagnose() -> str:
    """Where saves were looked for and what was there -- shown when find_saves() comes back empty.

    So a player can tell an empty save folder from one the tool cannot see or read, instead of
    staring at a bare "No save files found".
    """
    lines = []
    roots = save_roots()
    if roots:
        for base in roots:
            hits = glob(os.path.join(base, "*", "save*.hg"))
            lines.append(f"{base}: {len(hits)} Steam/GOG save file(s).")
    elif WINDOWS:
        lines.append(f"{DEFAULT_ROOT}: no Steam/GOG save folder here.")
    if WINDOWS:
        from nms_save import wgs
        lines.append(wgs.diagnose())
    return "\n".join(lines) or "No save locations were found for this operating system."
