"""The game's own icon for an item, as a PNG the page can show.

Every row of the item tables names a texture -- TEXTURES/UI/FRONTEND/ICONS/U4PRODUCTS/
PRODUCT.CASING.DDS and the like -- and all 3,482 of them live in one archive. Most are 256px
DDS, which a browser will not display, so one is pulled out of the archive when it is first
asked for, turned into a PNG at the size the page wants, and kept.

Lazily, one at a time: unpacking the lot would be hundreds of megabytes to look at a dozen items.
Opening the archive for a single icon measures 18ms and the convert 6ms, against nothing at all
once it is on disk.

When the archive cannot be read (a Game Pass copy), the page gets the 64px pictures shipped with
the tool instead, in item_pictures.zip. They are the same textures converted the same way.
write_shipped_pictures() rebuilds that file from a readable install after each game update.
"""
from __future__ import annotations

import functools
import io
import json
import os
import threading
import zipfile

from . import gamefiles, gamepath, items

ICON_PAK = "NMSARC.TexUI.pak"
CACHE = os.path.join(gamefiles.CACHE, "icons")
SIZES = (32, 64, 128, 256)      # what the page may ask for; anything else is refused
SHIPPED_PICTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "item_pictures.zip")
SHIPPED_SIZE = 64               # the size the shipped pictures are kept at


class IconError(RuntimeError):
    pass


def icon_path(item_id: str) -> str:
    """The game texture an item is drawn with, or "" if the game names none."""
    #  "^UP_LAS3#12345" is a rolled upgrade of UP_LAS3 and wears its icon.
    key = (item_id or "").lstrip("^").split("#")[0].upper()
    try:
        row = items.catalogue().get(key)
    except Exception:       # no game files: no icon, and the page carries on without one
        return ""
    return (row or {}).get("icon") or ""


def _cache_file(item_id: str, size: int) -> str:
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in item_id)
    return os.path.join(CACHE, "%s-%d.png" % (safe, size))


def _from_pak(texture: str) -> bytes:
    """The raw DDS out of the archive."""
    from hgpaktool import HGPAKFile
    want = texture.lower().lstrip("/")
    path = os.path.join(gamefiles.banks(), ICON_PAK)
    if not os.path.exists(path):
        raise IconError("%s is not in the game's archives" % ICON_PAK)
    with HGPAKFile(path) as pak:
        for _name, blob in pak.extract(filters=[want]):
            return blob
    raise IconError("the game has no texture %s" % texture)


def _each_texture(textures):
    """(texture, DDS bytes) for each name the archive holds, opening the archive once. Names it
    lacks are left out, so the caller can count them."""
    from hgpaktool import HGPAKFile
    with HGPAKFile(os.path.join(gamefiles.banks(), ICON_PAK)) as pak:
        for texture in textures:
            for _name, blob in pak.extract(filters=[texture]):
                yield texture, blob
                break


def _as_png(raw: bytes, size: int) -> bytes:
    """Any picture PIL can read, as a square RGBA PNG `size` across."""
    from PIL import Image
    im = Image.open(io.BytesIO(raw))
    im.load()
    im = im.convert("RGBA")
    if im.size != (size, size):
        im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


_shipped_lock = threading.Lock()    # one open zip serves every request thread, so reads take turns


@functools.lru_cache(maxsize=1)
def _shipped_zip():
    try:
        return zipfile.ZipFile(SHIPPED_PICTURES)
    except (OSError, zipfile.BadZipFile):
        return None


def _forget_shipped() -> None:
    z = _shipped_zip()
    if z is not None:
        z.close()
    _shipped_zip.cache_clear()


def shipped_picture(texture: str) -> bytes | None:
    """The shipped 64px PNG for a texture, or None if the tool does not carry one."""
    z = _shipped_zip()
    if z is None:
        return None
    with _shipped_lock:
        try:
            return z.read(texture.lower().lstrip("/"))
        except KeyError:
            return None


def _shipped_png(texture: str, size: int) -> bytes:
    raw = shipped_picture(texture)
    if raw is None:
        raise IconError("no picture for %s: the game's archives are locked and the tool has no copy" % texture)
    return raw if size == SHIPPED_SIZE else _as_png(raw, size)


def png(item_id: str, size: int = 64) -> bytes:
    """The item's icon as a PNG, square, `size` across. Raises IconError if there is none."""
    if size not in SIZES:
        raise IconError("icon size must be one of %s" % ", ".join(str(s) for s in SIZES))
    texture = icon_path(item_id)
    if not texture:
        raise IconError("no icon for %r" % item_id)
    out = _cache_file(item_id, size)
    try:
        with open(out, "rb") as f:
            return f.read()
    except OSError:
        pass
    try:
        raw = _from_pak(texture)
    except gamepath.GamePathError:          # archives locked: the copy shipped with the tool stands in
        return _shipped_png(texture, size)  # not cached, because the shipped copy is already on disk
    data = _as_png(raw, size)
    #  No lock around any of that: two slots asking for the same icon at once simply convert it
    #  twice, which costs 25ms and gives the same bytes, and a lock would have made a page full
    #  of items unpack them one after another.
    os.makedirs(CACHE, exist_ok=True)
    tmp = "%s.%d.part" % (out, threading.get_ident())   # written then renamed, so a reader
    with open(tmp, "wb") as f:                          # never sees half a file
        f.write(data)
    os.replace(tmp, out)
    return data


@functools.lru_cache(maxsize=1)
def have_icons() -> bool:
    """Whether this install has the archive the icons live in."""
    return os.path.exists(os.path.join(gamefiles.banks(), ICON_PAK))


def write_shipped_pictures(path: str = SHIPPED_PICTURES) -> int:
    """Rebuild the shipped pictures from the installed game, which must have its archives readable.

    Writes one 64px PNG for each texture the item tables name, plus a manifest saying which game
    build they came from. Returns how many pictures were written.
    """
    textures = sorted({str(row["icon"]).lower().lstrip("/")
                       for row in items.read_game_catalogue().values() if row.get("icon")})
    tmp = path + ".part"
    written = 0
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as z:
            for texture, raw in _each_texture(textures):
                z.writestr(texture, _as_png(raw, SHIPPED_SIZE))
                written += 1
            z.writestr("manifest.json", json.dumps(
                {"size": SHIPPED_SIZE, "count": written, "exe_build": items.exe_stamp()}, sort_keys=True))
        if written != len(textures):
            raise IconError("%d of %d textures are not in the game's archive"
                            % (len(textures) - written, len(textures)))
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    _forget_shipped()                   # Windows will not replace a file that is still open
    os.replace(tmp, path)
    return written
