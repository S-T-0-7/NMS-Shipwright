"""Game files the 3D view reads, kept for a machine that cannot read the game's archives.

The 3D view draws a ship from what is in the archives: the scene graphs that place each part, the
material that says how a part is drawn, the geometry of each mesh, the skin that bends the flying
ships, the colour maps, and the animations that park or fly a ship. A machine whose archives cannot
be read takes those from this copy. The copy holds them in a smaller form than the game has them:

  mesh:   the LOD0 meshes of one geometry (the only level the view draws) and the skin that bends
          them, as numpy arrays compressed with lzma. Normals stay as the file's packed codes.
  tex:    one colour map as an AVIF at full size. RGB only, because the viewer ignores alpha.
  scene, material, anim: the game's own bytes, compressed with lzma.

A reader uses the live file whenever the archives can be read, and the stored copy only when they
cannot (see `read` and model3d._stored_record). A file the copy never took is an error, not a quiet
miss. The colour maps are the one part that is not the game's own bytes: they are re-encoded, and
the viewer draws them a little differently from the DDS the archives hold.

The copy also carries the part lists and colour palettes that gamepack.json holds (gamepack.build),
so the Designer, the seed search and the colour options work from the same file. `install` writes
those beside the code as well: one copy is all a person needs to import.

`build` reads every file the view can need out of an install that can be read, and writes the copy
to data/gamecache. `install` checks a copy built on another PC and puts it where the app looks for
it. Rebuild after each game update.
"""
import io
import json
import lzma
import os
import shutil
import zipfile

import numpy as np

from nms_save import gamefiles, gamepath

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The first copy found is used: the one shipped with the code, then one built on this machine
# (data/gamecache, which git ignores), then the one imported in the app (the app's cache folder).
PACK_PATHS = (os.path.join(REPO, "nms_procgen", "filepack.zip"),
              os.path.join(REPO, "data", "gamecache", "filepack.zip"),
              os.path.join(gamefiles.CACHE, "filepack.zip"))
INDEX = "index.json"
FORMAT = 3
NO_COPY = ("the game's archives cannot be read, and there is no stored copy of the game files on this PC. "
           "Import one under Save > Game data, made on a PC where the game can be read.")
SWEEP_SEEDS = (0xA547AB958C97E439, 0xDABDF53F4A1E40C3)
TEX_QUALITY = 60     # AVIF quality of the colour maps; 55 to 70 is the useful range
TEX_SPEED = 6        # AVIF encoder effort: slower gives a smaller file at the same quality
TEX_SUBSAMPLING = "4:4:4"  # full colour resolution: 4:2:0 smears the sharp coloured edges of lights and screens
TEX_MAX_SIDE = None  # None keeps each colour map at full size; 1024 makes the copy smaller and the ships less sharp
LZMA_KINDS = ("scene", "material", "anim")   # stored as lzma; read back as the game's own bytes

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
                index = json.loads(z.read(INDEX).decode("utf-8"))
                if index.get("format") != FORMAT:
                    z.close()
                    raise gamepath.GamePathError(
                        f"{path} is a copy from another version of the tool. Rebuild it, or import a new one.")
                _STATE["zip"], _STATE["index"] = z, index
                break
    return _STATE["zip"], _STATE["index"]


def installed_at():
    """Where the copy this tool reads is, or None when there is none."""
    return next((path for path in PACK_PATHS if os.path.exists(path)), None)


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
    if member is None:
        return None
    data = z.read(member)
    return lzma.decompress(data) if kind in LZMA_KINDS else data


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


def _norm(path: str) -> str:
    return path.replace("\\", "/").lower()


def _walk_lod0(geometry, root, out):
    """Note the LOD0 mesh hashes of every geometry one scene can draw, as model3d._scene_meshes picks them."""
    from . import model3d
    stack = [(geometry, root, 0)]
    while stack:
        geo, node, depth = stack.pop()
        typ, name, _, attrs, children = node
        if depth > 12 or model3d._hidden(typ, name, attrs):
            continue
        if typ == "MESH":
            suffix = model3d.LOD_SUFFIX.search(name)
            if attrs.get("LODLEVEL", "0") != "0" or (suffix and suffix.group(1) != "0"):
                continue  # as model3d._scene_meshes: a lower level ends the branch here
            if attrs.get("HASH") and not model3d.EFFECTS.search(geo.upper()):
                out.setdefault(_norm(geo), set()).add(int(attrs["HASH"]))
        elif typ == "REFERENCE" and attrs.get("SCENEGRAPH"):
            sub = model3d._parsed(model3d._scene_path(attrs["SCENEGRAPH"]))
            if sub:
                stack.append((sub[0], sub[1], depth + 1))
        elif typ in ("COLLISION", "LIGHT", "EMITTER"):
            continue
        stack.extend((geo, c, depth) for c in children)


def _lod0_sets(found) -> dict:
    """{geometry: {mesh hash}} for every LOD0 mesh the view can draw, walked from the scenes read."""
    from . import model3d
    out: dict = {}
    for k, data in found.items():
        if k.startswith("scene:") and data is not None:
            parsed = model3d._parsed(k[len("scene:"):].upper())
            if parsed:
                _walk_lod0(parsed[0], parsed[1], out)
    return out


def _mesh_blob(geo: bytes, data: bytes, want: set) -> bytes:
    """The LOD0 meshes of one geometry, and its skin, as an lzma-packed npz."""
    from nms_save.gamefiles import array
    from . import model3d, skin
    G, _, _, _ = model3d._layouts()
    skinned = array(geo, 0x20 + G.off("SkinMatrixLayout"))[1] > 0
    meshes = model3d._convert_codes(geo, data)
    keep = [h for h in meshes if h in want]
    arrays = {"hashes": np.array(keep, np.uint64), "skinned": np.array(skinned)}
    for i, h in enumerate(keep):
        p, codes, uv, idx = meshes[h]
        arrays[f"p{i}"], arrays[f"u{i}"], arrays[f"t{i}"] = p, codes, uv
        arrays[f"i{i}"] = idx.astype(np.uint16) if len(idx) and int(idx.max()) < 65536 else idx
    if skinned:
        try:
            rec = skin.skin_record(geo, data)
        except Exception:  # the live path draws such a part rigid too (see skin.prepare)
            rec = None
        if rec is not None:
            arrays["ids"] = rec["ids"]
            arrays["blend"] = np.array(rec["blend"] is not None)
            if rec["blend"] is not None:
                bh = [h for h in rec["blend"] if h in want]
                arrays["bhashes"] = np.array(bh, np.uint64)
                for j, h in enumerate(bh):
                    arrays[f"b{j}"], arrays[f"w{j}"] = rec["blend"][h]
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return lzma.compress(buf.getvalue(), preset=6)


def _tex_blob(dds: bytes) -> bytes:
    """One colour map as an AVIF of its RGB, at full size unless TEX_MAX_SIDE says otherwise."""
    from PIL import Image
    with Image.open(io.BytesIO(dds)) as im:
        im.load()
        rgb = im.convert("RGB")
    if TEX_MAX_SIDE and max(rgb.size) > TEX_MAX_SIDE:
        rgb.thumbnail((TEX_MAX_SIDE, TEX_MAX_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    rgb.save(out, "AVIF", quality=TEX_QUALITY, speed=TEX_SPEED, subsampling=TEX_SUBSAMPLING)
    return out.getvalue()


def build(path: str = None) -> dict:
    """Read the game files the 3D view uses out of the install and write the stored copy.

    The install has to be readable, and this is best run in a fresh process: a cache filled earlier
    would answer for a file without it being read. Returns how many files of each kind were stored.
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
    # The part lists and colour palettes come from the same install, so one copy carries them all.
    from nms_procgen import gamepack
    parts = gamepack.build()
    with open(gamepack.PACK_PATHS[1], "rb") as f:
        pack_bytes = f.read()
    lod0 = _lod0_sets(found)
    index, members = {"format": FORMAT, "exe_build": items.exe_stamp(), "files": {}}, []

    def add(k, data):
        if data is None:
            index["files"][k] = None
            return
        name = f"{len(members):05d}.bin"
        index["files"][k] = name
        members.append((name, data))

    for k in sorted(found):
        kind, _, rest = k.partition(":")
        data = found[k]
        if kind == "dds":
            add(f"tex:{rest}", None if data is None else _tex_blob(data))
        elif kind in LZMA_KINDS:
            add(k, None if data is None else lzma.compress(data, preset=6))
    for k in sorted(found):
        kind, _, g = k.partition(":")
        if kind != "geo":
            continue
        geo, data = found[k], found.get(f"data:{g}")
        if geo is None or data is None or len(geo) < 0x400 or len(data) < 0x40:
            add(f"mesh:{g}", None)  # the game has no meshes for it (or the read was cut short)
        else:
            add(f"mesh:{g}", _mesh_blob(geo, data, lod0.get(g, set())))
    index["gamepack"] = "gamepack.bin"
    members.append(("gamepack.bin", lzma.compress(pack_bytes, preset=6)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    forget()  # Windows will not replace a file that is open
    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for name, data in members:
            z.writestr(name, data)
        z.writestr(INDEX, json.dumps(index), compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp, path)
    kinds: dict = {}
    for k, member in index["files"].items():
        kind = k.split(":", 1)[0]
        files, absent = kinds.get(kind, (0, 0))
        kinds[kind] = (files + 1, absent + (member is None))
    size = {}
    for name, data in members:
        size[name] = len(data)
    return {"path": path, "zip_bytes": os.path.getsize(path), "parts": parts,
            "stored_bytes": sum(size.values()),
            "kinds": {k: {"files": n, "absent": a} for k, (n, a) in sorted(kinds.items())}}


def install(source: str, dest: str = None) -> dict:
    """Check a copy built on another PC, then put it where the app looks for it: the 3D copy at `dest`,
    and the part lists and colour palettes beside it, where gamepack reads them. Returns both paths."""
    from nms_procgen import gamepack
    dest = dest or PACK_PATHS[0]
    with zipfile.ZipFile(source) as z:
        index = json.loads(z.read(INDEX).decode("utf-8"))
        if index.get("format") != FORMAT or "files" not in index:
            raise ValueError(f"{source} is not a copy this version of the tool reads: rebuild it where the game can be read")
        if not any(k.startswith("mesh:") and v for k, v in index["files"].items()):
            raise ValueError(f"{source} holds no meshes, so it cannot draw a ship")
        if "gamepack" not in index:
            raise ValueError(f"{source} has no part lists or colour palettes in it: rebuild it")
        pack_bytes = lzma.decompress(z.read(index["gamepack"]))
    json.loads(pack_bytes.decode("utf-8"))  # a part list that does not parse is refused here, not in the Designer
    forget()
    gamepack.forget()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    shutil.copyfile(source, tmp)
    os.replace(tmp, dest)
    pack_dest = os.path.join(os.path.dirname(dest), os.path.basename(gamepack.PACK_PATHS[0]))
    tmp = pack_dest + ".part"
    with open(tmp, "wb") as f:
        f.write(pack_bytes)
    os.replace(tmp, pack_dest)
    gamepack.forget()
    return {"zip": dest, "gamepack": pack_dest}


if __name__ == "__main__":
    # Run through the package copy: the readers import that one, and a build set up here would miss them.
    import sys
    from nms_procgen import filepack as _package_copy
    args = sys.argv[1:]
    if not args:
        try:
            print(_package_copy.build())
        except gamepath.GamePathError as e:
            sys.exit(f"Cannot build a copy on this PC: {e}")
    elif len(args) == 2 and args[0] == "import":
        try:
            print(_package_copy.install(args[1]))
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            sys.exit(f"Cannot import {args[1]}: {e}")
    else:
        sys.exit("usage: python -m nms_procgen.filepack                 build a copy from this PC's install\n"
                 "       python -m nms_procgen.filepack import FILE     use a copy built on another PC")
