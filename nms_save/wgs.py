"""Xbox / PC Game Pass saves: the Windows "WGS" Connected-Storage container format.

No Man's Sky bought through the Xbox app (PC Game Pass) or the Microsoft Store does not keep its
saves as save.hg files. It keeps them in the Gaming Services container store at

    %LOCALAPPDATA%\\Packages\\HelloGames.NoMansSky_*\\SystemAppData\\wgs\\<user>\\

where each save is a blob file with a GUID name, listed in a binary ``containers.index`` plus a
per-container ``container.<n>`` file that says which blob is current. The bytes inside the blob are
an ordinary .hg payload -- the same LZ4-chunked-or-plain-JSON that codec.py already reads -- so
once this module hands back the blob the rest of the tool treats a Game Pass save exactly like a
Steam one.

Format (little-endian throughout) verified against the community reader
Z1ni/XGP-save-extractor and the Xbox-One-Research save-games wiki:

  containers.index
    uint32  type/version
    int32   container count
    wstr    package display name   (console saves; empty on PC)
    wstr    store package / AUMID
    uint64  FILETIME
    uint32  unknown
    wstr    id
    8 bytes unknown
    then, per container:
      wstr    name                 (e.g. "save.hg")
      wstr    name (duplicate)
      wstr    text (a quoted hex number)
      uint8   generation n         -> container.<n>
      uint32  save type
      16      folder GUID (uuid bytes_le; folder = its 32 hex digits, upper-case)
      uint64  FILETIME
      8 bytes unknown
      uint32  blob size
      4 bytes unknown

  container.<n>
    uint32  0x00000004
    int32   file count
    then, per file:
      128     name, UTF-16LE, NUL-padded (64 code units)
      16      blob GUID (uuid bytes_le; file on disk = its 32 hex digits, upper-case)
      16      blob GUID again (a copy; the two differ only mid-write)

A save here has no single path to point at, so it is named by a handle string instead:

    xbox-wgs:<user-dir>\x1f<container-name>

read(), write() and the backup helpers all take that handle. Writing never edits a blob in place:
it drops a fresh blob under a new GUID, writes a new container.<n+1>, then swaps the one byte in
the index that chooses the generation -- so a crash mid-write leaves the old generation intact and
still selected. Backups go to the tool's own cache, never into the wgs folder: the game enumerates
that folder itself and a stray file in it could confuse its own save list.

None of this is a reason to let the game run while writing, and Xbox cloud sync can roll an edit
back the same way Steam Cloud does -- close the game (and let the Xbox app finish syncing) first.
"""
from __future__ import annotations

import os
import re
import struct
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from glob import glob

PREFIX = "xbox-wgs:"
SEP = "\x1f"
INDEX_NAME = "containers.index"
#  Newer Xbox / Game Pass builds name a save container Slot1Auto / Slot1Manual (slot and kind in
#  the name) rather than the Steam-style save.hg / save2.hg; older ones used save.hg here too.
_SLOT_RE = re.compile(r"slot(\d+)(auto|manual)$", re.I)
_FILETIME_EPOCH = 11644473600        # seconds between 1601-01-01 and 1970-01-01 UTC
_NAME_FIELD = 128                    # bytes: 64 UTF-16 code units, NUL-padded


class WgsError(RuntimeError):
    pass


# --------------------------------------------------------------------- handles

def is_handle(path) -> bool:
    return isinstance(path, str) and path.startswith(PREFIX)


def make_handle(user_dir: str, name: str) -> str:
    return f"{PREFIX}{user_dir}{SEP}{name}"


def split_handle(handle: str) -> tuple[str, str]:
    user_dir, _, name = handle[len(PREFIX):].rpartition(SEP)
    if not user_dir or not name:
        raise WgsError(f"Not a Game Pass save handle: {handle!r}")
    return user_dir, name


# ----------------------------------------------------------------- primitives

def _rd_wstr(buf: bytes, pos: int) -> tuple[str, int]:
    (n,) = struct.unpack_from("<i", buf, pos)
    start, end = pos + 4, pos + 4 + n * 2
    if end > len(buf) or n < 0:
        raise WgsError("containers.index: string runs past end of file")
    return buf[start:end].decode("utf-16-le", "replace").rstrip("\x00"), end


def _guid_name(raw16: bytes) -> str:
    """The on-disk folder/file name for a 16-byte GUID: its 32 hex digits, upper-case."""
    return uuid.UUID(bytes_le=bytes(raw16)).hex.upper()


def _now_filetime() -> int:
    return int((time.time() + _FILETIME_EPOCH) * 10_000_000)


def _atomic_write(path: str, data: bytes) -> None:
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ------------------------------------------------------------- index + entries

@dataclass
class Entry:
    name: str
    num: int            # generation: which container.<n> is live
    folder: bytes       # folder GUID (raw 16 bytes)
    size: int           # blob size the index records
    num_off: int        # byte offset of the generation in the index
    created_off: int    # byte offset of the entry's FILETIME
    size_off: int       # byte offset of the blob size


def _parse_index(raw: bytes) -> list[Entry]:
    """Walk containers.index, recording each entry and the offsets write() patches."""
    pos = 4                                   # type/version
    (count,) = struct.unpack_from("<i", raw, pos); pos += 4
    _, pos = _rd_wstr(raw, pos)               # package display name (empty on PC)
    _, pos = _rd_wstr(raw, pos)               # store package / AUMID
    pos += 8                                  # FILETIME
    pos += 4                                  # unknown
    _, pos = _rd_wstr(raw, pos)               # id
    pos += 8                                  # unknown
    entries = []
    for _ in range(count):
        name, pos = _rd_wstr(raw, pos)
        _, pos = _rd_wstr(raw, pos)           # duplicate name
        _, pos = _rd_wstr(raw, pos)           # quoted-hex text
        num_off = pos
        num = raw[pos]; pos += 1
        pos += 4                              # save type
        folder = bytes(raw[pos:pos + 16]); pos += 16
        created_off = pos; pos += 8           # FILETIME
        pos += 8                              # unknown
        size_off = pos
        (size,) = struct.unpack_from("<I", raw, pos); pos += 4
        pos += 4                              # unknown
        entries.append(Entry(name, num, folder, size, num_off, created_off, size_off))
    return entries


def _parse_container(raw: bytes) -> list[tuple[str, bytes, bytes]]:
    pos = 4                                   # 0x00000004
    (fcount,) = struct.unpack_from("<i", raw, pos); pos += 4
    files = []
    for _ in range(fcount):
        name = raw[pos:pos + _NAME_FIELD].decode("utf-16-le", "replace").rstrip("\x00")
        pos += _NAME_FIELD
        g1 = bytes(raw[pos:pos + 16]); pos += 16
        g2 = bytes(raw[pos:pos + 16]); pos += 16
        files.append((name, g1, g2))
    return files


def _build_container(name: str, blob_guid: uuid.UUID) -> bytes:
    nb = name.encode("utf-16-le")[:_NAME_FIELD]
    nb = nb + b"\x00" * (_NAME_FIELD - len(nb))
    return b"\x04\x00\x00\x00" + struct.pack("<i", 1) + nb + blob_guid.bytes_le + blob_guid.bytes_le


# -------------------------------------------------------------- read one entry

def _locate(user_dir: str, name: str):
    """Return (index_raw, entry, container_folder, blob_path) for one save."""
    index_path = os.path.join(user_dir, INDEX_NAME)
    with open(index_path, "rb") as f:
        index_raw = f.read()
    entry = next((e for e in _parse_index(index_raw) if e.name == name), None)
    if entry is None:
        raise WgsError(f"No container named {name!r} in {index_path}")
    folder = os.path.join(user_dir, _guid_name(entry.folder))
    cpath = os.path.join(folder, f"container.{entry.num}")
    with open(cpath, "rb") as f:
        files = _parse_container(f.read())
    chosen = next((f for f in files if f[0] == name), files[0] if files else None)
    if chosen is None:
        raise WgsError(f"container.{entry.num} for {name!r} lists no files")
    blob = os.path.join(folder, _guid_name(chosen[1]))
    if not os.path.exists(blob):                    # the two GUIDs differ only mid-write
        blob = os.path.join(folder, _guid_name(chosen[2]))
    return index_raw, entry, folder, blob


def read(handle: str) -> bytes:
    user_dir, name = split_handle(handle)
    _index, _entry, _folder, blob = _locate(user_dir, name)
    with open(blob, "rb") as f:
        return f.read()


def write(handle: str, data: bytes) -> None:
    """Store `data` as a fresh generation of this save (copy-on-write; see module docstring)."""
    user_dir, name = split_handle(handle)
    index_raw, entry, folder, old_blob = _locate(user_dir, name)

    new_num = entry.num + 1
    if new_num > 255:
        new_num = 1
    new_guid = uuid.uuid4()
    new_blob = os.path.join(folder, new_guid.hex.upper())
    old_cpath = os.path.join(folder, f"container.{entry.num}")
    new_cpath = os.path.join(folder, f"container.{new_num}")

    # Lay down the new generation beside the old one, which stays selected until the index swaps.
    _atomic_write(new_blob, data)
    _atomic_write(new_cpath, _build_container(name, new_guid))

    patched = bytearray(index_raw)
    patched[entry.num_off] = new_num
    struct.pack_into("<I", patched, entry.size_off, len(data))
    struct.pack_into("<Q", patched, entry.created_off, _now_filetime())
    _atomic_write(os.path.join(user_dir, INDEX_NAME), bytes(patched))

    for stale in (old_cpath, old_blob):             # now unreferenced; tidy best-effort
        try:
            os.remove(stale)
        except OSError:
            pass


# ----------------------------------------------------------------- discovery

def _wgs_dirs() -> list[str]:
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    return glob(os.path.join(base, "HelloGames.NoMansSky_*", "SystemAppData", "wgs"))


def _user_dirs() -> list[str]:
    out = []
    for wgs_dir in _wgs_dirs():
        try:
            entries = os.listdir(wgs_dir)
        except OSError:
            continue
        for entry in entries:
            if entry == "t" or "backup" in entry.lower():
                continue
            full = os.path.join(wgs_dir, entry)
            if os.path.exists(os.path.join(full, INDEX_NAME)):
                out.append(full)
    return out


def _is_save_name(name: str) -> bool:
    """A real save container, not AccountData or a manifest (mf_...).

    Two naming schemes in the wild: Steam-style save.hg / save2.hg, and the newer Xbox / Game Pass
    Slot1Auto / Slot1Manual / Slot2Auto ... Both are accepted; AccountData falls through.
    """
    return bool((name.startswith("save") and name.endswith(".hg")) or _SLOT_RE.match(name))


def list_saves() -> list[dict]:
    """Every Game Pass save on this machine, as dicts the locator wraps into SaveFile rows."""
    out = []
    for user_dir in _user_dirs():
        try:
            with open(os.path.join(user_dir, INDEX_NAME), "rb") as f:
                entries = _parse_index(f.read())
        except (OSError, WgsError, struct.error):
            continue
        tag = os.path.basename(user_dir).split("_")[0][:6] or "xbox"
        for e in entries:
            if not _is_save_name(e.name):
                continue
            try:
                _i, _e, _folder, blob = _locate(user_dir, e.name)
                st = os.stat(blob)
                mtime, size = st.st_mtime, st.st_size
            except (OSError, WgsError, struct.error):
                mtime, size = 0.0, e.size
            out.append({"handle": make_handle(user_dir, e.name),
                        "profile": f"Game Pass ({tag})", "name": e.name,
                        "mtime": mtime, "size": size})
    return out


def diagnose() -> str:
    """A plain account of the Game Pass save store, for when no saves were found.

    It lets a player tell apart "I have no Game Pass saves here" (expected on Steam/GOG, or
    before the first in-game save), "the store is there but empty", and "the index would not
    read" (a format change worth reporting) -- without running anything by hand.
    """
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    if not glob(os.path.join(base, "HelloGames.NoMansSky_*")):
        return ("No Microsoft Store / Game Pass copy is registered on this Windows account "
                "(nothing under %LOCALAPPDATA%\\Packages\\HelloGames.NoMansSky_*). That is normal "
                "for a Steam or GOG copy; if you play on Game Pass, sign in to Windows with the "
                "account you play on.")
    wgs_dirs = _wgs_dirs()
    if not wgs_dirs:
        return ("Found the Game Pass copy but no save store inside it yet (no "
                "SystemAppData\\wgs folder). Launch No Man's Sky, make a save, then try again.")
    lines = []
    for wgs_dir in wgs_dirs:
        try:
            names = os.listdir(wgs_dir)
        except OSError as e:
            lines.append(f"  {wgs_dir}: Windows is blocking this app from reading it "
                         f"({e.__class__.__name__}).")
            continue
        users = [n for n in names if n != "t" and "backup" not in n.lower()
                 and os.path.exists(os.path.join(wgs_dir, n, INDEX_NAME))]
        if not users:
            lines.append(f"  {wgs_dir}: no save containers yet -- make a save in-game, then retry.")
            continue
        for u in users:
            full = os.path.join(wgs_dir, u)
            try:
                with open(os.path.join(full, INDEX_NAME), "rb") as f:
                    entries = _parse_index(f.read())
            except (OSError, WgsError, struct.error) as e:
                lines.append(f"  {full}: could not read the save index ({e.__class__.__name__}: "
                             f"{e}) -- the Game Pass save format may have changed; this part of "
                             "the tool needs updating.")
                continue
            saves = sorted(e.name for e in entries if _is_save_name(e.name))
            tail = " -- " + ", ".join(saves) + "." if saves else " (no save entries)."
            lines.append(f"  {full}: {len(saves)} save(s){tail}")
    return "Game Pass save store:\n" + "\n".join(lines)


# ------------------------------------------------------------------- backups

def _backup_dir(handle: str) -> str:
    from nms_save import gamepath
    user_dir, name = split_handle(handle)
    key = "%s__%s" % (os.path.basename(user_dir), name)
    key = "".join(c if c.isalnum() or c in "._" else "_" for c in key)
    return os.path.join(gamepath.SETTINGS_DIR, "wgs_backups", key)


def backup_path_for(handle: str) -> str:
    _user, name = split_handle(handle)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder = _backup_dir(handle)
    candidate = os.path.join(folder, f"{name}.{stamp}.bak")
    n = 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{name}.{stamp}-{n}.bak")
        n += 1
    return candidate


def backup(handle: str) -> str:
    """Copy the save's current bytes into the tool cache; return the backup path."""
    data = read(handle)
    dest = backup_path_for(handle)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    _atomic_write(dest, data)
    return dest


def backups_of(handle: str) -> list[str]:
    """Every backup this tool has made of `handle`, oldest first (by the stamp in the name)."""
    from nms_save.save import _BACKUP_NAME
    _user, name = split_handle(handle)
    folder = _backup_dir(handle)
    head = name + "."
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    mine = sorted(n for n in names if n.startswith(head) and _BACKUP_NAME.fullmatch(n[len(head):]))
    return [os.path.join(folder, n) for n in mine]
