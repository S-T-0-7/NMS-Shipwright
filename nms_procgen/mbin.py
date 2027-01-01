"""Reader for NMS *.DESCRIPTOR.MBIN files (cTkModelDescriptorList trees)."""
import functools
import os
import struct

from nms_save import gamepath

from . import gamepack

_BUNDLED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "gamedata")


#  The procedural things this tool can take apart, and where each one's descriptions live. A
#  checked-out source tree may carry a copy of a folder, which is used as it stands; anything it
#  does not have is copied out of the player's own No Man's Sky the first time it is needed.
#  Checked per folder rather than once for "models", because a tree holding the spacecraft and
#  nothing else used to be taken as holding everything.
TREES = {
    "spacecraft": "models/common/spacecraft",
    "multitool": "models/common/weapons/multitool",
}


# Read from the stored copy when the archives cannot be read (see gamepack).
PACKED = "<gamepack>"


@functools.lru_cache(maxsize=None)
def gamedata_dir(tree: str = "spacecraft") -> str:
    """Folder holding the part descriptions of `tree` (see TREES), or PACKED for the stored copy."""
    sub = TREES[tree]
    if os.path.isdir(os.path.join(_BUNDLED, *sub.split("/"))):
        return _BUNDLED
    from nms_save import gamefiles
    try:
        return gamefiles.extract(os.path.join(gamefiles.CACHE, "gamedata"),
                                 [sub + "/*.descriptor.mbin"], "NMSARC.EntitySceneMBIN.pak",
                                 keep_dirs=True)
    except gamepath.GamePathError:
        if not gamepack.has("descriptors"):
            raise
        return PACKED


def tree_of(path: str) -> str:
    """Which TREES folder a game path belongs to."""
    low = path.replace("\\", "/").lower()
    for name, sub in TREES.items():
        if low.startswith(sub):
            return name
    return "spacecraft"


def __getattr__(name):  # GAMEDATA stays as a name, but is looked up when used
    if name == "GAMEDATA":
        return gamedata_dir()
    raise AttributeError(name)


def _i64(b, p): return struct.unpack_from("<q", b, p)[0]
def _i32(b, p): return struct.unpack_from("<i", b, p)[0]
def _u32(b, p): return struct.unpack_from("<I", b, p)[0]
def _cstr(b, p, n): return b[p:p + n].split(b"\0", 1)[0].decode("ascii", "replace")


def _model_list(b, pos, root_hash):
    """cTkModelDescriptorList at pos -> [{"type", "opts": [{"id", "name", "refs", "kids"}]}]."""
    off, cnt = _i64(b, pos), _i32(b, pos + 8)
    groups = []
    for i in range(cnt):
        g = pos + off + i * 0x20                      # cTkResourceDescriptorList
        doff, dcnt = _i64(b, g), _i32(b, g + 8)
        opts = []
        for j in range(dcnt):
            d = g + doff + j * 0xC8                   # cTkResourceDescriptorData
            roff, rcnt = _i64(b, d + 0x30), _i32(b, d + 0x38)
            refs = []
            for k in range(rcnt):
                vp = d + 0x30 + roff + k * 0x10
                so, sl = _i64(b, vp), _i32(b, vp + 8)
                refs.append(b[vp + so:vp + so + sl].split(b"\0", 1)[0].decode() if sl else "")
            coff, ccnt = _i64(b, d + 0x20), _i32(b, d + 0x28)
            kids = []
            for c in range(ccnt):
                e = d + 0x20 + coff + c * 0x10
                toff, name_hash = _i64(b, e), _u32(b, e + 8)
                if toff and name_hash == root_hash:   # only nested cTkModelDescriptorLists
                    kids.append(_model_list(b, e + toff, root_hash))
            opts.append({"id": _cstr(b, d, 0x20), "name": _cstr(b, d + 0x44, 0x80),
                         "refs": refs, "kids": kids})
        groups.append({"type": _cstr(b, g + 0x10, 0x10), "opts": opts})
    return groups


@functools.lru_cache(maxsize=None)
def ref_to_descriptor(ref, gamedata=None):
    """'MODELS/.../X.SCENE.MBIN' -> local path of its X.DESCRIPTOR.MBIN, or None.

    From the stored copy the answer is the descriptor's key in it instead.
    """
    gamedata = gamedata or gamedata_dir(tree_of(ref))
    rel = ref.lower().replace("\\", "/")
    if not rel.endswith(".scene.mbin"):
        return None
    rel = rel[:-len(".scene.mbin")] + ".descriptor.mbin"
    if gamedata == PACKED:
        return rel if rel in _stored_trees() else None
    full = os.path.join(gamedata, *rel.split("/"))
    return full if os.path.exists(full) else None


@functools.lru_cache(maxsize=None)
def load_descriptor(path, gamedata=None):
    """Parse a descriptor file (absolute, or relative to gamedata). Cached; don't mutate."""
    if not os.path.isabs(path):
        gamedata = gamedata or gamedata_dir(tree_of(path))
        if gamedata == PACKED:
            key = path.replace("\\", "/").lower()
            if key not in _stored_trees():
                raise FileNotFoundError(f"{path} is not in the stored game data")
            return _stored_trees()[key]
        path = os.path.join(gamedata, *path.replace("\\", "/").split("/"))
    with open(path, "rb") as f:
        b = f.read()
    return _model_list(b, 0x20, _u32(b, 12))


def _stored_trees() -> dict:
    """{key: descriptor tree} from the stored copy (see gamepack)."""
    return gamepack.section("descriptors") or {}


def build_descriptors() -> dict:
    """{key: parsed tree} for every descriptor in TREES, read out of the archives."""
    from nms_save import gamefiles
    out = {}
    for sub in TREES.values():
        folder = gamefiles.extract(os.path.join(gamefiles.CACHE, "gamedata-pack"),
                                   [sub + "/*.descriptor.mbin"], "NMSARC.EntitySceneMBIN.pak",
                                   keep_dirs=True)
        base = os.path.join(folder, *sub.split("/"))
        for dirpath, _, names in os.walk(base):
            for name in names:
                if name.lower().endswith(".descriptor.mbin"):
                    full = os.path.join(dirpath, name)
                    with open(full, "rb") as f:
                        b = f.read()
                    key = os.path.relpath(full, folder).replace("\\", "/").lower()
                    out[key] = _model_list(b, 0x20, _u32(b, 12))
    return out
