"""Parsed game data, for a machine that cannot read the game's archives.

Some of what the ship and generator code needs is read out of the archives: the part trees, the
palettes, the texture lists, the scene graphs and the material maps. Once parsed these are small
plain data, so `build` reads them out of an install once and writes them to one file. The readers
use the live files whenever the archives can be read, and this copy only when they cannot. That is
the same rule nms_save/shipped.py follows.

Geometry and the DDS textures are not in here. They are large, so model3d and shiptex still read
them from the archives only.
"""
import functools
import json
import os

from nms_save import gamefiles, gamepath

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The first copy found is used: the one shipped with the code, then one built on this machine
# (data/gamecache, which git ignores), then the one imported in the app (the app's cache folder).
PACK_PATHS = (os.path.join(REPO, "nms_procgen", "gamepack.json"),
              os.path.join(REPO, "data", "gamecache", "gamepack.json"),
              os.path.join(gamefiles.CACHE, "gamepack.json"))


def key(path: str) -> str:
    """How every section is keyed: lower case, forward slashes."""
    return path.replace("\\", "/").lower()


@functools.lru_cache(maxsize=1)
def _pack():
    for path in PACK_PATHS:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    return None


def forget():
    """Forget what was read, so the next reader sees a copy written since."""
    _pack.cache_clear()


def has(name: str) -> bool:
    data = _pack()
    return data is not None and name in data


def section(name: str):
    """One section as stored, or None when there is no copy or it has no such section."""
    data = _pack()
    return None if data is None else data.get(name)


def read_or_pack(name: str, live, lookup: str = None):
    """`live()` when the archives can be read; otherwise what the stored copy holds.

    With `lookup`, that is the entry under that key. A key the copy never stored is an error, not
    a quiet miss: an incomplete copy must not draw a wrong ship. Only an unreadable install falls
    back; any other failure belongs to the reader and is shown as it is.
    """
    try:
        return live()
    except gamepath.GamePathError as locked:
        data = section(name)
        if data is None:
            raise
        if lookup is None:
            return data
        if lookup not in data:
            raise gamepath.GamePathError(
                f"{lookup} is not in the stored copy of the game data, and the game's archives cannot be "
                "read to fill it in. Rebuild the copy from an install that can be read.") from locked
        return data[lookup]


def refs_in(groups) -> list:
    """Every scene reference in a parsed part tree, kid lists included."""
    out = []
    for group in groups:
        for opt in group["opts"]:
            out += [r for r in opt["refs"] if r]
            for kid in opt["kids"]:
                out += refs_in(kid)
    return out


def _scenes_in(node, found):
    name, material, scenegraph, children = node
    if material:
        found["materials"].add(material)
    if scenegraph:
        found["refs"].add(scenegraph)
    for child in children:
        _scenes_in(child, found)


def build(path: str = None) -> dict:
    """Read the archives once and write the stored copy. The install has to be readable."""
    from nms_save import items
    from nms_procgen import mbin, textures
    from nms_procgen.generator import ROOTS

    path = path or PACK_PATHS[1]
    descriptors = mbin.build_descriptors()
    palettes = [[cols.tolist(), int(n)] for cols, n in textures._palettes_live()]
    scenes, materials, lists, seen = {}, {}, {}, set()

    def store_list(lst):
        if key(lst) not in lists:
            lists[key(lst)] = textures._texture_list_live(lst)   # None where the game has no such list

    def store_material(mat):
        if key(mat) in materials:
            return
        entry = textures._material_entry_live(mat)
        materials[key(mat)] = entry
        for m in entry["maps"]:
            if m:
                store_list(textures.list_name(m))

    pending = ["MODELS/" + root[len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")
               for root in ROOTS.values() if root.startswith("models/")]
    for tree in descriptors.values():
        pending += [r for r in refs_in(tree) if r.lower().endswith(".scene.mbin")]
    while pending:
        ref = pending.pop()
        if key(ref) in seen:
            continue
        seen.add(key(ref))
        nodes = textures._scene_nodes_live(ref)
        scenes[key(ref)] = nodes   # None where the game has no such scene; the copy says so too
        if nodes is None:
            continue
        found = {"materials": set(), "refs": set()}
        _scenes_in(nodes, found)
        pending += [r for r in found["refs"] if key(r) not in seen]
        for mat in found["materials"]:
            store_material(mat)
    # The hull-mode search (textures._mode_pick) reads these two; no ship scene leads to them.
    store_material(textures.PRIMARY_MATERIAL)
    store_list(textures.PRIMARY_LIST)

    data = {"exe_build": items.exe_stamp(), "descriptors": descriptors, "palettes": palettes,
            "scenes": scenes, "materials": materials, "lists": lists}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, path)
    forget()
    counts = {name: len(value) for name, value in data.items() if name != "exe_build"}
    counts["bytes"] = os.path.getsize(path)
    return counts
