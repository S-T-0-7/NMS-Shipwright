"""Game files the 3D view reads, kept for a machine that cannot read the game's archives.

The 3D view draws a ship from four kinds of file in the archives: the scene graphs that place each
part, the material that says how a part is drawn, the geometry of each mesh, and the animations that
park or fly a ship. It also paints with DDS textures. They are stored here as the game has them, not
parsed, so the readers run the same code on the stored bytes as on the live ones.

A reader uses the live file whenever the archives can be read, and the stored copy only when they
cannot (see `read`). A file the copy never took is an error, not a quiet miss.

`build` reads every file the 3D view can need out of an install that can be read, and writes the copy
to data/gamecache, which git ignores. Rebuild it after each game update, as with gamepack.json.
"""
import json
import os
import zipfile

from nms_save import gamepath

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The first copy found is used. A copy built on this machine goes to data/gamecache, which git ignores.
PACK_PATHS = (os.path.join(REPO, "nms_procgen", "filepack.zip"),
              os.path.join(REPO, "data", "gamecache", "filepack.zip"))
INDEX = "index.json"
NO_COPY = ("the game's archives cannot be read, and there is no stored copy of the game files on this PC. "
           "Build one on a PC where the game can be read.")
SWEEP_SEEDS = (0xA547AB958C97E439, 0xDABDF53F4A1E40C3)

_STATE: dict = {}   # the open copy once read: {"zip": ZipFile or None, "index": dict or None}
_CAPTURE = None     # {key: bytes or None} while build() reads the live files


def key(kind: str, path: str) -> str:
    path = path.replace("\\", "/").lower()
    return f"{kind}:{path}"


def _load():
    if "index" not in _STATE:
        _STATE["zip"], _STATE["index"] = None, None
        for path in PACK_PATHS:
            if os.path.exists(path):
                z = zipfile.ZipFile(path)
                _STATE["zip"] = z
                _STATE["index"] = json.loads(z.read(INDEX).decode("utf-8"))
                break
    return _STATE["zip"], _STATE["index"]


def forget():
    """Let go of the open copy, so the next reader sees one written since."""
    z = _STATE.get("zip")
    if z is not None:
        z.close()
    _STATE.clear()


def stored(kind: str, path: str, locked: Exception):
    """The stored bytes of one file, or None where the game has no such file.

    `locked` is the GamePathError the live read raised. It is re-raised when the copy cannot answer,
    so the caller sees the lock, not a guess.
    """
    if _CAPTURE is not None:  # a build reads the live files or fails; it never fills in from an old copy
        raise locked
    z, index = _load()
    if index is None:
        raise gamepath.GamePathError(NO_COPY) from locked
    k = key(kind, path)
    if k not in index["files"]:
        raise gamepath.GamePathError(
            f"{path} is not in the stored copy of the game files, and the archives cannot be read to fill it "
            "in. Rebuild the copy from an install that can be read.") from locked
    member = index["files"][k]
    return None if member is None else z.read(member)


def remember(kind: str, path: str, data) -> None:
    """Note one live file for a build. Does nothing outside a build."""
    if _CAPTURE is not None:
        _CAPTURE[key(kind, path)] = data


def capturing() -> bool:
    """Whether a build is reading the live files, so no cache may answer in place of the install."""
    return _CAPTURE is not None


def read(kind: str, path: str, live):
    """`live()` while the archives can be read, otherwise the stored bytes of this file."""
    try:
        data = live()
    except gamepath.GamePathError as locked:
        return stored(kind, path, locked)
    remember(kind, path, data)
    return data


def _ship_root(ship):
    """The scene a ship or multi-tool is drawn from, as model3d finds it."""
    from .generator import ROOTS
    return "MODELS/" + ROOTS[ship][len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")


def _every_mesh(path, seen, geometry, maps):
    """Note what a scene, and every scene it references, can draw with.

    Every mesh is looked at, hidden or not, and every material it names is read. A seed draws a subset
    of these, so one walk covers them all. The one thing a seed can do that this cannot is a fallback
    that draws a mesh the walk skipped; nothing the game ships needs it.
    """
    from . import model3d, shiptex
    if path in seen:
        return
    seen.add(path)
    scene = model3d._parsed(path)
    if not scene:
        return
    scene_geometry, root = scene
    if scene_geometry:
        geometry.add(scene_geometry)
    stack = [root]
    while stack:
        typ, name, _, attrs, children = stack.pop()
        if typ == "MESH" and attrs.get("MATERIAL"):
            material = attrs["MATERIAL"]
            model3d._material_class(material)  # reads the material's class and shader
            suffix = model3d.LOD_SUFFIX.search(name)
            lod0 = attrs.get("LODLEVEL", "0") == "0" and not (suffix and suffix.group(1) != "0")
            if lod0 and attrs.get("HASH") and not model3d.EFFECTS.search(scene_geometry.upper()):
                tex = shiptex.colour_map(material)
                if tex:
                    maps.add(tex)
        elif typ == "REFERENCE" and attrs.get("SCENEGRAPH"):
            _every_mesh(model3d._scene_path(attrs["SCENEGRAPH"]), seen, geometry, maps)
        stack.extend(children)


def _sweep():
    """Draw everything the 3D view can draw, from the install, so that each file is read once.

    Every option of a ship is picked at once, which walks every scene a seed could reach, and the
    ordinary seeds are drawn on top as a check. Both states are drawn for each ship, because each
    reads its own animation and skeleton files. The tool's DDS textures are read last, from the
    colour maps the meshes came out with.
    """
    from . import anim, corvette_parts, model3d, shiptex
    from .generator import ROOTS, all_parts
    maps: set = set()

    def draw(model):
        maps.update(tex for _, tex in model["groups"] if tex)

    for ship in ROOTS:
        options = sorted({p for ps in all_parts(ship).values() for p in ps})
        for flying in (False, True):
            draw(model3d.ship_model(0, ship, options, False, flying))
            for seed in SWEEP_SEEDS:
                draw(model3d.ship_model(seed, ship, None, True, flying))
    for ship in model3d.SPECIAL_SCENES:
        for flying in (False, True):
            draw(model3d.ship_model(0, ship, None, True, flying))
    for anims in anim.SHIP_ANIMS.values():
        for a in anims:
            anim.pose_locals(a.path)
    roots = [model3d.SPECIAL_SCENES[s] for s in model3d.SPECIAL_SCENES] + [_ship_root(s) for s in ROOTS]
    for mid in sorted(corvette_parts.catalogue()):
        corvette_parts.snaps_for(mid)
        corvette_parts.drawable(mid)
        turned = corvette_parts.draw_for(mid)
        roots += [scene for scene, _ in turned]
        modules = [(scene, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), turn) for scene, turn in turned]
        if modules:
            draw(model3d.corvette_model(modules))
    geometry: set = set()
    seen: set = set()
    for path in roots:
        _every_mesh(path, seen, geometry, maps)
    if geometry:
        model3d._extract(sorted(geometry))  # the raw geometry and its data; the skin reads them too
    for g in sorted(geometry):
        model3d._parsed(g.replace(".GEOMETRY.MBIN", ".SCENE.MBIN"))  # the joint scene a skinned part reads
    for tex in sorted(maps):
        shiptex.blob(tex)


def build(path: str = None) -> dict:
    """Read the game files the 3D view uses out of the install and write the stored copy.

    The install has to be readable. Returns how many files of each kind were stored.
    """
    global _CAPTURE
    from nms_save import items
    path = path or PACK_PATHS[1]
    _CAPTURE = {}
    try:
        _sweep()
        found = _CAPTURE
    finally:
        _CAPTURE = None
    index, members = {"exe_build": items.exe_stamp(), "files": {}}, []
    for n, k in enumerate(sorted(found)):
        data = found[k]
        if data is None:
            index["files"][k] = None
        else:
            index["files"][k] = f"{n:05d}.bin"
            members.append((index["files"][k], data))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    forget()  # Windows will not replace a file that is open
    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in members:
            z.writestr(name, data)
        z.writestr(INDEX, json.dumps(index))
    os.replace(tmp, path)
    kinds: dict = {}
    for k, data in found.items():
        kind = k.split(":", 1)[0]
        count, absent, size = kinds.get(kind, (0, 0, 0))
        kinds[kind] = (count + 1, absent + (data is None), size + len(data or b""))
    return {"path": path, "zip_bytes": os.path.getsize(path),
            "kinds": {k: {"files": n, "absent": a, "bytes": s} for k, (n, a, s) in sorted(kinds.items())}}


if __name__ == "__main__":
    # Run through the package copy: the readers import that one, and a build set up here would miss them.
    from nms_procgen import filepack as _package_copy
    print(_package_copy.build())
