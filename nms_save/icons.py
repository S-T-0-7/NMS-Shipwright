"""The game's own icon for an item, as a PNG the page can show.

Every row of the item tables names a texture -- TEXTURES/UI/FRONTEND/ICONS/U4PRODUCTS/
PRODUCT.CASING.DDS and the like -- and all 1,749 of them live in one archive. They are 256px
DDS, which a browser will not display, so one is pulled out of the archive when it is first
asked for, turned into a PNG at the size the page wants, and kept.

Lazily, one at a time: unpacking the lot would be 140MB of textures to look at a dozen items.
Opening the archive for a single icon measures 18ms and the convert 6ms, against nothing at all
once it is on disk.
"""
from __future__ import annotations

import functools
import io
import os
import threading

from . import gamefiles, items

ICON_PAK = "NMSARC.TexUI.pak"
CACHE = os.path.join(gamefiles.CACHE, "icons")
SIZES = (32, 64, 128, 256)      # what the page may ask for; anything else is refused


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
    from PIL import Image
    im = Image.open(io.BytesIO(_from_pak(texture)))
    im.load()
    im = im.convert("RGBA")
    if im.size != (size, size):
        im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    data = buf.getvalue()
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
