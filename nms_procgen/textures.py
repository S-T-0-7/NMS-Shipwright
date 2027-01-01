# seed -> ship colours, texture modes + decals, following NMS.exe.
# colours: palette table gen (exeaddr "palette_table") fills 66 base palettes x 5 colours
#   from the resource seed. verified vs nms.center "colors" for 5 fighter seeds.
# textures: each sampler loads <map>.TEXTURE.MBIN, layers merged by (Name, Group), probs +
#   weights averaged. then MWC(seed), per layer in order:
#   - prob>0: 1 step, x = s0/(2^32-1), used if prob > x
#   - used + not SelectToMatchBase: 1 more step for weighted pick
#   - SelectToMatchBase: take the option named like the one picked for BASE
#   colour = table[palette].colours[alt] (alt>3 -> colour 3, 6 -> override, 7 -> none).
# WARN: all maths is float32 like the game. dont switch to float64, picks will drift.
from __future__ import annotations

import functools
import os
import re

import numpy as np

from nms_save import gamefiles, gamemeta
from nms_save.gamefiles import array, cstr, f32, i32, read, vstr

from . import filepack, gamepack
from .generator import ROOTS, all_parts, generate, parse_seed

K, C1, C2, M64 = 0x5A76F899, 0x64DD81482CBD31D7, 0xE36AA5C613612997, (1 << 64) - 1
INV = np.float64(1.0 / 4294967295.0)
PALETTE_NAMES = (
    "Grass Plant Leaf Wood Rock Stone Crystal Sand Dirt Metal Paint Plastic Fur Scale Feather Water Cloud Sky "
    "Space Underbelly Undercoat Snow SkyHorizon SkyFog SkyHeightFog SkySunset SkyNight WaterNear SpaceCloud "
    "SpaceBottom SpaceSolar SpaceLight Warrior Scientific Trader WarriorAlt ScientificAlt TraderAlt RockSaturated "
    "RockLight RockDark PlanetRing Custom_Head Custom_Torso Custom_Chest_Armour Custom_Backpack Custom_Arms "
    "Custom_Hands Custom_Legs Custom_Feet Cave GrassAlt BioShip_Body BioShip_Underbelly BioShip_Cockpit "
    "SailShip_Sails Freighter FreighterPaint PirateBase PirateAlt SpaceStationBase SpaceStationAlt "
    "SpaceStationLights DeepWaterBioLum Slime Hulk").split()
ALT_NAMES = ("Primary", "Alternative1", "Alternative2", "Alternative3", "Alternative4", "Unique", "MatchGround", "None")
PAINT, UNDERCOAT = 10, 20
CACHE = gamefiles.CACHE
TEX_DIR = os.path.join(CACHE, "shiptex")


def _dir(sub, pattern, pak):
    return gamefiles.extract(os.path.join(TEX_DIR, sub),
                             list(pattern) if isinstance(pattern, (list, tuple)) else [pattern],
                             pak, keep_dirs=True)


#  Everything the tool draws from the game's own models: the spacecraft, and the multi-tools,
#  which are built the same way out of the same kind of parts.
DRAWN = ("models/common/spacecraft", "models/common/weapons/multitool")


def _game_path(folder, path):
    return os.path.join(folder, *path.lower().split("/"))


# ---------------------------------------------------------------- palettes --

def _mix64(x):
    x = ((x ^ (x >> 33)) * C1) & M64
    x = ((x ^ (x >> 33)) * C2) & M64
    return x ^ (x >> 33)


def _state(seed):
    lo, hi = seed & 0xFFFFFFFF, seed >> 32
    return [lo or 1, (((lo >> 16) | (lo << 16)) & 0xFFFFFFFF) ^ hi ^ lo]


def _step(st):
    t = st[0] * K + st[1]
    st[0], st[1] = t & 0xFFFFFFFF, t >> 32
    return st[0]


def _child(st):
    s = list(st)
    a = _step(s)
    return _mix64((_step(s) << 32) | a), s


def _palettes_live():
    """[(64 RGBA colours, NumColours)] read from BASECOLOURPALETTES.MBIN."""
    folder = _dir("colours", "metadata/simulation/solarsystem/colours/basecolourpalettes.mbin", "NMSARC.Precache.pak")
    b = read(_game_path(folder, "metadata/simulation/solarsystem/colours/basecolourpalettes.mbin"))
    out = []
    for p in range((len(b) - 0x20) // 0x410):
        o = 0x20 + p * 0x410
        cols = np.frombuffer(b, np.float32, 256, o).reshape(64, 4)
        out.append((cols, i32(b, o + 0x400)))
    return out


@functools.lru_cache(maxsize=1)
def palettes():
    """[(64 RGBA colours, NumColours)] from BASECOLOURPALETTES.MBIN, or from the stored copy."""
    rows = gamepack.read_or_pack("palettes", lambda: [[cols.tolist(), int(n)] for cols, n in _palettes_live()])
    return [(np.asarray(cols, np.float32).reshape(64, 4), int(n)) for cols, n in rows]


def _norm(mode, i):
    if mode == 1:
        return 0
    if mode == 2:
        return ((i % 8) // 4 + (i // 32) * 8) * 4
    if mode == 3:
        return i % 8
    if mode == 4:
        return ((i % 8) // 2 + (i // 16) * 8) * 2
    return i


def _palette(pals, p, st, n=5):
    cols, idxs = [], []
    table, mode = pals[p]
    for _ in range(n):
        a, b = _step(st) >> 29, _step(st) >> 29
        i = {1: 0, 2: ((b >> 2) + (a >> 2) * 8) * 4, 3: b, 4: ((b >> 1) + (a >> 1) * 8) * 2}.get(mode, b + a * 8)
        c = table[_norm(mode, i)]
        for _tries in range(64):  # the game re-rolls a colour that repeats an earlier one
            if not any(np.sum((c[:3] - d[:3]) ** 2, dtype=np.float32) < np.float32(2.3283064365386963e-10)
                       for d in cols):
                break
            i = (i + 1) % 64
            c = table[_norm(mode, i)]
        cols.append(c)
        idxs.append(i)
    return cols, idxs


@functools.lru_cache(maxsize=256)
def palette_table(seed):
    """[(5 colours, 5 indices)] per palette for this seed."""
    pals = palettes()
    st, table, saved = _state(parse_seed(seed)), [None] * len(pals), None
    for p in range(52):
        if p == PAINT:
            saved = list(st)
        table[p] = _palette(pals, p, st)
    c1, rest = _child(st)
    c2, _ = _child(rest)
    for p in (32, 35, 34, 37, 33, 36):  # race palettes share one seed
        table[p] = _palette(pals, p, _state(c1))
    table[0] = _palette(pals, 0, _state(c2))
    grass = _state(c2)
    table[51] = _palette(pals, 51, grass)
    tail = _state(_child(grass)[0])
    for p in range(52, len(pals)):
        table[p] = _palette(pals, p, saved if p == 56 else tail)
    return table


def colour(table, palette, alt, override=None):
    if alt == 7:
        return None
    if alt == 6:
        return override
    return table[palette][0][alt if alt <= 3 else 3]


# ------------------------------------------------------------ texture lists --

@functools.lru_cache(maxsize=1)
def _layouts():
    m = gamemeta.exe_meta()
    tl = m.layout("cTkProceduralTextureList")
    layer = m.element(tl, "Layers")
    opt = m.element(layer, "Textures")
    pal = m.element(opt, "Palette")
    return tl, layer, opt, pal


def _texture_list_live(path):
    """Parsed *.TEXTURE.MBIN (game path), or None if the game has no such list."""
    folder = _dir("lists", "textures/*.texture.mbin", "NMSARC.Precache.pak")
    full = _game_path(folder, path)
    if not os.path.exists(full):
        return None
    tl, ly, op, pa = _layouts()
    b = read(full)
    gamemeta.check(tl, b, full)
    layers = []
    for i in range(tl.fields["Layers"]["count"] or 8):
        L = 0x20 + tl.off("Layers") + i * ly.size
        base, n = array(b, L + ly.off("Textures"))
        opts = []
        for j in range(n):
            o = base + j * op.size
            p = o + op.off("Palette")
            opts.append({"name": cstr(b, o + op.off("Name"), 0x20), "alt": i32(b, p + pa.off("ColourAlt")),
                         "palette": i32(b, p + pa.off("Palette")), "weight": f32(b, o + op.off("Probability")),
                         "use": i32(b, o + op.off("TextureGameplayUse")), "texture": vstr(b, o + op.off("TextureName"))})
        layers.append({"name": cstr(b, L + ly.off("Name"), 0x10), "group": cstr(b, L + ly.off("Group"), 0x10),
                       "prob": f32(b, L + ly.off("Probability")), "match_base": bool(b[L + ly.off("SelectToMatchBase")]),
                       "options": opts})
    return layers


@functools.lru_cache(maxsize=None)
def texture_list(path):
    """Parsed *.TEXTURE.MBIN (game path), or None if the game has no such list."""
    return gamepack.read_or_pack("lists", lambda: _texture_list_live(path), gamepack.key(path))


def pick(merged, seed, table):
    """[(layer, option or None)] for merged layers [(layer, count, [(option, count)])]."""
    f = np.float32
    st = _state(parse_seed(seed))
    out = []
    for layer, lcount, opts in merged:
        prob = f(layer["prob_sum"]) / f(lcount)
        chosen = None
        if prob > 0:
            x = f(np.float64(_step(st)) * INV)
            if prob > x and layer["match_base"]:
                chosen = "match"
            elif prob > x:
                weights = [f(o["weight_sum"]) / f(c) for o, c in opts]
                total = f(0)
                for w in weights:
                    total = f(total + w)
                r = f(f(np.float64(_step(st)) * INV) * total)
                acc = f(0)
                for (o, _), w in zip(opts, weights):
                    acc = f(acc + w)
                    if acc > r:
                        chosen = o
                        break
        out.append([layer, chosen, opts])
    base = next((c for l, c, _ in out if l["name"] == "BASE" and isinstance(c, dict)), None)
    for row in out:
        if row[1] == "match":
            row[1] = next((o for o, _ in row[2] if base and o["name"] == base["name"]), None)
    return [(l, c) for l, c, _ in out]


# TextureGameplayUse. A spacecraft list tags every option 0, but the robot list a sentinel ship
# draws from tags its OVERLAY options: POLICE is 1 and the four ship ones are 2. Taking only 0
# threw that whole layer away, which is why a sentinel never picked an overlay and its second
# colour could not be predicted.
USE_ANY, USE_SENTINEL = 0, 2


def merge(lists, use=USE_ANY):
    """Merge the layers of several texture lists (one per material sampler), as the game does.

    `use` is the gameplay use whose options count here, besides the untagged ones.
    """
    merged = []
    for layers in lists:
        for layer in layers:
            if not layer["options"]:
                continue
            key = (layer["name"], layer["group"])
            slot = next((m for m in merged if m[0]["key"] == key), None)
            if slot is None:
                slot = [dict(layer, key=key, prob_sum=np.float32(0)), 0, []]
                merged.append(slot)
            slot[0]["prob_sum"] = np.float32(slot[0]["prob_sum"] + np.float32(layer["prob"]))
            slot[1] += 1
            for o in layer["options"]:
                okey = (o["name"], o["alt"], o["palette"])
                have = next((x for x in slot[2] if x[0]["okey"] == okey), None)
                if have is None:
                    if o["use"] not in (USE_ANY, use):
                        continue
                    have = [dict(o, okey=okey, weight_sum=np.float32(0)), 0]
                    slot[2].append(have)
                have[0]["weight_sum"] = np.float32(have[0]["weight_sum"] + np.float32(o["weight"]))
                have[1] += 1
    return [(m[0], m[1], [(o, c) for o, c in m[2]]) for m in merged]


# ------------------------------------------------------- scenes & materials --

@functools.lru_cache(maxsize=1)
def _scene_layouts():
    m = gamemeta.exe_meta()
    node = m.layout("cTkSceneNodeData")
    mat = m.layout("cTkMaterialData")
    return node, m.element(node, "Attributes"), mat, m.element(mat, "Samplers")


def _scene_live(path):
    folder = _dir("scenes", [d + "/*.scene.mbin" for d in DRAWN], "NMSARC.EntitySceneMBIN.pak")
    full = _game_path(folder, path)
    return read(full) if os.path.exists(full) else None


def _scene(path):
    """The raw .scene.mbin bytes, or None if the game has no such scene."""
    b = filepack.read("scene", path, lambda: _scene_live(path))
    if b is not None:
        gamemeta.check(_scene_layouts()[0], b, path)
    return b


def _material_live(material):
    # Both model folders, as material_entry reads them: the same folder and stamp, whatever was asked first.
    folder = _dir("materials", [d + "/*.material.mbin" for d in DRAWN], "NMSARC.MetadataEtc.pak")
    full = _game_path(folder, material)
    return read(full) if os.path.exists(full) else None


def material_file(material):
    """The raw .material.mbin bytes for one material path, or None if the game has no such file."""
    return filepack.read("material", material, lambda: _material_live(material))


def material_maps(material):
    """The sampler maps of one material, in order, read from its raw file (see material_file).

    Empty if the game has no such material. Texture lists are not read here: the 3D view needs the
    maps alone, and keeping the lists out means the raw files are the only source it depends on.
    """
    b = material_file(material)
    if b is None:
        return ()
    _, _, mat, smp = _scene_layouts()
    gamemeta.check(mat, b, material)
    base, n = array(b, 0x20 + mat.off("Samplers"))
    return tuple(vstr(b, base + k * smp.size + smp.off("Map")) for k in range(n))


def _node_of(b, o):
    """The scene node at offset o, as [name, material, scenegraph, children]."""
    node, attr, _, _ = _scene_layouts()
    name = vstr(b, o + node.off("Name"))
    base, n = array(b, o + node.off("Attributes"))
    attrs = {cstr(b, base + k * attr.size + attr.off("Name"), 0x10):
             vstr(b, base + k * attr.size + attr.off("Value")).replace("\\", "/") for k in range(n)}
    base, n = array(b, o + node.off("Children"))
    return [name, attrs.get("MATERIAL", ""), attrs.get("SCENEGRAPH", ""),
            [_node_of(b, base + k * node.size) for k in range(n)]]


def _scene_nodes_live(path):
    b = _scene(path)
    return None if b is None else _node_of(b, 0x20)


@functools.lru_cache(maxsize=None)
def scene_nodes(path):
    """A scene's node tree (see _node_of), from the archives or the stored copy. None if there is no such scene."""
    return gamepack.read_or_pack("scenes", lambda: _scene_nodes_live(path), gamepack.key(path))


def _walk_nodes(node, keep, out):
    name, material, scenegraph, children = node
    if not keep(name):
        return
    if material:
        out["materials"].add(material)
    if scenegraph:
        out["refs"].add(scenegraph)
    for child in children:
        _walk_nodes(child, keep, out)


def list_name(map_path):
    """The texture list a sampler map belongs to: the map's name with its extensions swapped."""
    return re.sub(r"(\.[^./]*){1,4}$", "", map_path) + ".TEXTURE.MBIN"


def _material_entry_live(path):
    folder = _dir("materials", [d + "/*.material.mbin" for d in DRAWN], "NMSARC.MetadataEtc.pak")
    full = _game_path(folder, path)
    if not os.path.exists(full):
        return {"maps": [], "lists": {}}
    _, _, mat, smp = _scene_layouts()
    b = read(full)
    gamemeta.check(mat, b, full)
    base, n = array(b, 0x20 + mat.off("Samplers"))
    maps, lists = [], {}
    for k in range(n):
        m = vstr(b, base + k * smp.size + smp.off("Map"))
        maps.append(m)
        if not m:
            continue
        lst = list_name(m)
        if texture_list(lst):
            lists[lst] = lists.get(lst, 0) + 1
    return {"maps": maps, "lists": lists}


@functools.lru_cache(maxsize=None)
def material_entry(path):
    """{"maps": the sampler maps in order, "lists": {texture list: samplers using it}} for a material."""
    return gamepack.read_or_pack("materials", lambda: _material_entry_live(path), gamepack.key(path))


def material_lists(path):
    """{texture list path: number of samplers using it} for a material."""
    return material_entry(path)["lists"]


def ship_materials(seed, ship):
    """Materials on the parts `seed` builds (the root scene with unpicked options removed)."""
    root = "MODELS/" + ROOTS[ship][len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")
    options = {p for ps in all_parts(ship).values() for p in ps}
    chosen = {pid for _, pid in generate(seed, ship)}
    lod = re.compile(r"LOD\d$")

    def keep(name):
        up = name.upper()
        return up not in options or lod.sub("", up) in chosen or up in chosen
    out, todo, seen = {"materials": set(), "refs": set()}, [root], set()
    while todo:
        path = todo.pop()
        if path.upper() in seen:
            continue
        seen.add(path.upper())
        nodes = scene_nodes(path)
        if nodes:
            _walk_nodes(nodes, keep, out)
        todo.extend(r for r in out["refs"] if r.upper() not in seen)
    return sorted(out["materials"])


def ship_look(seed, ship):
    """Colours, texture modes and decals `seed` gives this ship type."""
    seed = parse_seed(seed)
    table = palette_table(seed)
    picks = {}
    for material in ship_materials(seed, ship):
        lists = material_lists(material)
        if not lists:
            continue
        merged = merge([texture_list(p) for p, c in lists.items() for _ in range(c)],
                       USE_SENTINEL if ship == "sentinel" else USE_ANY)
        for layer, opt in pick(merged, seed, table):
            key = (os.path.basename(next(iter(lists))).split(".")[0], layer["name"])
            if opt is None or key in picks:
                continue
            rgb = colour(table, opt["palette"], opt["alt"])
            picks[key] = {"list": key[0], "layer": layer["name"], "option": opt["name"],
                          "palette": PALETTE_NAMES[opt["palette"]] if opt["palette"] < len(PALETTE_NAMES) else opt["palette"],
                          "alt": ALT_NAMES[opt["alt"]] if 0 <= opt["alt"] < len(ALT_NAMES) else opt["alt"],
                          "rgb": None if rgb is None else [round(float(v), 4) for v in rgb[:3]]}
    paint, under = table[PAINT], table[UNDERCOAT]
    swatch = lambda t, k: {"index": t[1][k], "rgb": [round(float(v), 4) for v in t[0][k][:3]]}
    return {
        "seed": f"0x{seed:016X}", "ship": ship,
        "colours": {"primary": swatch(paint, 0), "secondary": swatch(paint, 1), "undercoat": swatch(under, 0),
                    "decal1": swatch(paint, 2), "decal2": swatch(paint, 3)},
        "textures": sorted(picks.values(), key=lambda p: (p["list"], p["layer"])),
    }


#  ------------------------------------------------------- what a seed may colour --
#
#  Not everything the game builds from a seed is coloured by it. A model's colours come from the
#  texture lists its materials point at: a list offers layers, each layer options, and an option
#  names the palette its colour is drawn from. A material with no list at all has its colours
#  baked into the texture, and no seed changes them.
#
#  Of the sixteen multi-tools the game builds, six carry no texture list on any material (the
#  grub cannon, the fishing rod, the gravity gun, the swarm and retro tools and the Atlantid
#  staff), four draw from a palette that is not Paint (the Atlantid and Exotic tools off Rock,
#  the bone staff off Custom_Hands, the ruin staff off SkyNight), and the rest take the Paint
#  palette like a ship.
PAINTABLE_PALETTES = (PAINT, UNDERCOAT)

#  The Sentinel multi-tool is the awkward one. Its body binds the same material the Sentinel
#  ship's hull does -- SENTINELPROC, down to the same three maps -- and that list's BASE layer
#  reads Paint/Primary, so by the data alone the seed should colour it like an interceptor.
#  In game it does not: Sentinel tools come out the same whatever their seed.
#
#  The mechanism is almost certainly the OVERLAY layer of that list. Its options are tagged with
#  a gameplay use: the four an interceptor draws from are use 2, and POLICE -- the one left for
#  a sentinel that is not a ship -- is use 1, and points at SENTINELPROC.OVERLAY.1.DDS. That is
#  the same sheet that was measured covering an interceptor at full alpha, and the one overlay
#  that was watched burying a paint job in game (see OVERLAY_STEPS below). An opaque overlay
#  over a painted base is a tool whose seed cannot reach its surface.
#
#  Reported from the game rather than proved here, so it is one name to change if it turns out
#  otherwise.
UNPAINTED_IN_GAME = ("sentinel_tool", "sentinel_tool_b")


@functools.lru_cache(maxsize=None)
def palettes_for(ship):
    """Every palette the game could colour this model from, by name.

    Structural rather than per-seed: it asks what the materials offer, not what one seed picked.
    A few seeds are walked rather than one, because which materials a model carries depends on
    the parts it grew -- a standard tool's rare shapes are made of different pieces from its
    ordinary one.
    """
    out = set()
    for material in {m for seed in (0, 1, 0x11, 0x33, 0x66, 0xDEADBEEF)
                     for m in ship_materials(seed, ship)}:
        for path in material_lists(material):
            for layer in texture_list(path) or []:
                for opt in layer["options"]:
                    out.add(PALETTE_NAMES[opt["palette"]] if opt["palette"] < len(PALETTE_NAMES)
                            else str(opt["palette"]))
    return frozenset(out)


@functools.lru_cache(maxsize=None)
def paint_alts_for(ship):
    """Which slots of the Paint palette this model is actually drawn in, by name.

    A ship is given five paint slots and spends them on its own things; a standard multi-tool
    spends Primary and Alternative1 on its base plate and Unique on its body. Asking the model
    which it uses is what keeps a colour picker from offering a slot that paints nothing.
    """
    out = set()
    for material in {m for seed in (0, 1, 0x11, 0x33, 0x66, 0xDEADBEEF)
                     for m in ship_materials(seed, ship)}:
        for path in material_lists(material):
            for layer in texture_list(path) or []:
                for opt in layer["options"]:
                    #  6 is "match the ground" and 7 is "no colour": neither is a slot anyone
                    #  can choose, so neither belongs in a picker.
                    if opt["palette"] == PAINT and 0 <= opt["alt"] < 6:
                        out.add(ALT_NAMES[opt["alt"]])
    return frozenset(out)


def seed_paints(ship) -> bool:
    """Does a seed colour this model, or is it the same whatever seed built it?"""
    if ship in UNPAINTED_IN_GAME:
        return False
    return bool(palettes_for(ship) & {PALETTE_NAMES[p] for p in PAINTABLE_PALETTES})


PAINT_ALTS = ("Primary", "Alternative1", "Alternative2", "Alternative3", "Alternative4")


def paint_channels(seed, ship):
    """[{"alt", "layers"}] -- the paint slots this ship really draws, and what each paints.

    A ship is not one colour and a trim: the game gives it five paint slots, and which of them a
    ship uses comes out of its own texture lists. A fighter spends Alternative2 on signage and
    Alternative4 on a tertiary trim; a sentinel interceptor draws its hull from Alternative1 and
    only its pincers from Primary, and then only on seeds whose overlay reads Alternative1 (see
    USE_SENTINEL). Offering a slot the ship never draws paints nothing.
    """
    used = {}
    for t in ship_look(seed, ship)["textures"]:
        if t["palette"] != "Paint" or t["alt"] not in PAINT_ALTS:
            continue
        used.setdefault(t["alt"], []).append(t["layer"])
    return [{"alt": a, "layers": sorted(set(used[a]))} for a in PAINT_ALTS if a in used]


# Which overlay an interceptor wears is one draw: FIXED takes the first two steps of the
# stream, then OVERLAY's own two, and its four options carry equal weight, so the fourth
# output lands in one of four equal buckets. Checked against pick() over 300 seeds, all
# 300 agreeing.
#
# Only the first bucket, option "1", hides the paint. Checked in game 2026-10-25 by painting
# four interceptors the same green: the two on option 2 came out green, the two on option 1
# stayed their seed's orange. The sheets say why -- OVERLAY.1.DDS covers the whole sheet at
# full alpha while OVERLAY.2.DDS covers 85% at an average of 218, so only the first is opaque
# enough to bury what is underneath. Options 3 and 4 read the paint outright.
OVERLAY_STEPS = 4
# Options 1 and 3 draw their own body colour and the paint never reaches it; 2 and 4 let it
# through. Watched in game 2026-10-25, one variable at a time: three overlay-3 ships, one
# left alone, one painted green, one painted black, came out black, black with green pincers,
# and black. The green pincers are the BASE layer, which takes the paint on any seed -- it is
# the body that is fixed. Overlay 1 does the same in orange-brown instead.
PAINTED_BODY = (1, 3)   # buckets of four, i.e. options "2" and "4"

# What each overlay draws with, measured off its own sheet, and what that comes out as on an
# unpainted ship -- every interceptor watched in game so far agrees:
#   1  warm brown, covers the sheet outright  -> orange
#   2  neutral grey, lets the base through    -> whatever the base is, muted
#   3  the darkest sheet of the four          -> near black, whatever the seed
#   4  blue, and only a sixth of the sheet    -> the base, with a trim
BLACK_OVERLAY = "3"


def overlay_bucket(s0, s1):
    """Vectorised: which of the four overlay options a seed draws, as 0-3."""
    a0, a1 = s0, s1
    for _ in range(OVERLAY_STEPS):
        a0, a1 = _np_steps(a0, a1, 1)
    x = (a0.astype(np.float64) * INV).astype(np.float32)
    return (x * np.float32(4.0)).astype(np.float32).astype(np.int64)


def overlay_mask(s0, s1, options):
    """Vectorised: True where the seed's overlay is one of `options` (names, "1".."4")."""
    want = {int(o) - 1 for o in options}
    bucket = overlay_bucket(s0, s1)
    keep = np.zeros(len(bucket), bool)
    for b in want:
        keep |= bucket == b
    return keep


def paintable_mask(s0, s1):
    """Vectorised: True where an interceptor seed's overlay lets the paint reach its body."""
    bucket = overlay_bucket(s0, s1)
    keep = np.zeros(len(bucket), bool)
    for b in PAINTED_BODY:
        keep |= bucket == b
    return keep


def overlay_of(seed):
    """The overlay option one interceptor seed draws, as the texture list names it."""
    overlay = next((t for t in ship_look(seed, "sentinel")["textures"] if t["layer"] == "OVERLAY"), None)
    return overlay["option"] if overlay else ""


# The mean colour of each OVERLAY option's sheet, measured off the DDS and lined up against
# every interceptor watched in game: 1 reads orange, 3 reads black, and those two are what the
# ship wears unpainted. 2 and 4 are thin or patchy enough that the coat underneath shows, so
# their colour comes from the palette like any other ship's.
OVERLAY_RGB = {"1": (85, 70, 58), "3": (48, 45, 43)}


def overlay_colour(seed, ship):
    """The body colour an interceptor is born with, or None when the coat under it shows.

    The long-standing seed -> sentinel colour question turned out to be the wrong question: the
    unpainted body is the overlay option's own sheet, not anything derived from the seed's
    palette. Our palette model answers for interceptors and answers wrongly -- it called a ship
    white that renders pure black -- so where the overlay decides, it decides here too.
    """
    if ship != "sentinel":
        return None
    rgb = OVERLAY_RGB.get(overlay_of(seed))
    return [c / 255 for c in rgb] if rgb else None


def hull_takes_paint(seed, ship):
    """Whether paint reaches this ship's body, which on an interceptor is not a given.

    BASE is the coat under everything and takes the paint on any seed -- on an interceptor it
    is the pincers. OVERLAY goes over the body, and of its four options two draw a colour of
    their own that the paint never gets through: 1 in orange-brown and 3 in near black. Half
    of all seeds, then, and which half decides the colour the ship is stuck with. 2 and 4 let
    the paint through, 4 giving a separate trim as well. Every other ship type shows BASE.

    Watched in game 2026-10-25, a colour at a time: overlay 2 went green, overlay 1 stayed
    orange, and three overlay-3 ships -- bare, green, and black -- all kept black bodies.
    """
    if ship != "sentinel":
        return True
    return overlay_of(seed) in ("2", "4")


# ------------------------------------------------------ search on the look --

PRIMARY_LIST = "TEXTURES/COMMON/SPACECRAFT/FIGHTERS/SHARED/PRIMARY.TEXTURE.MBIN"
PRIMARY_MATERIAL = "MODELS/COMMON/SPACECRAFT/FIGHTERS/WINGS/WINGS_G/WINGSG/PRIMARY.MATERIAL.MBIN"
#  "body" is the fourth colour of the Paint palette. A ship spends it on decals, which is why it
#  was not worth searching for; a multi-tool is drawn in it -- its trim material, which carries
#  97% of the tool, reads Paint/Unique, and alt Unique and alt Alternative4 both come out as the
#  palette's fourth colour (see colour()). So on a tool this is the colour of the whole thing.
LOOK_KEYS = ("primary", "secondary", "body", "undercoat", "mode")


@functools.lru_cache(maxsize=1)
def _mode_pick():
    """(option names, float32 running weights) of the shared hull paint's BASE layer."""
    count = material_lists(PRIMARY_MATERIAL).get(PRIMARY_LIST, 1)
    merged = merge([texture_list(PRIMARY_LIST)] * count)
    layer, lcount, opts = merged[0]
    assert layer["name"] == "BASE" and not layer["match_base"]
    f, acc, cum = np.float32, np.float32(0), []
    for o, c in opts:
        acc = f(acc + f(o["weight_sum"]) / f(c))
        cum.append(acc)
    return [o["name"] for o, _ in opts], np.array(cum, np.float32), f(layer["prob_sum"]) / f(lcount)


def mode_names():
    names, cum, _ = _mode_pick()
    return [n for n, w in zip(names, np.diff(np.concatenate([[0], cum]))) if w > 0]


def look_keys(seed):
    """The searchable part of a seed's look: Paint Primary/Secondary and Undercoat colour indices, hull mode."""
    pals, seed = palettes(), parse_seed(seed)
    st = _state(seed)
    for _ in range(PAINT * 10):  # every earlier palette takes 5 colours x 2 steps (re-rolls take none)
        _step(st)
    paint = _palette(pals, PAINT, st)
    for _ in range((UNDERCOAT - PAINT - 1) * 10):
        _step(st)
    under = _palette(pals, UNDERCOAT, st, 1)
    names, cum, prob = _mode_pick()
    st = _state(parse_seed(seed))
    mode = None
    if prob > np.float32(np.float64(_step(st)) * INV):
        r = np.float32(np.float32(np.float64(_step(st)) * INV) * cum[-1])
        k = int(np.searchsorted(cum, r, side="right"))
        mode = names[k] if k < len(names) else None
    return {"primary": paint[1][0], "secondary": paint[1][1], "body": paint[1][3],
            "undercoat": under[1][0], "mode": mode}


def _np_steps(s0, s1, n):
    K64, M32 = np.uint64(K), np.uint64(0xFFFFFFFF)
    for _ in range(n):
        t = s0 * K64 + s1
        s0, s1 = t & M32, t >> np.uint64(32)
    return s0, s1


def look_mask(s0, s1, want):
    """Vectorised pre-filter for look_keys; want = {key: collection of allowed values}.

    "body" is not pre-filtered. It is the palette's fourth colour, and each colour after the
    first may be re-rolled when it repeats an earlier one, which the exact draw handles by
    looping and this does not -- the secondary row already has to allow for one such re-roll.
    Leaving it out costs speed, not correctness: look_matches checks every key exactly on the
    seeds that get through.
    """
    ok = np.ones(len(s0), bool)
    sh = np.uint64(29)
    with np.errstate(over="ignore"):
        if want.get("mode"):
            names, cum, prob = _mode_pick()
            a0, a1 = _np_steps(s0, s1, 1)
            x = (a0.astype(np.float64) * INV).astype(np.float32)
            b0, _ = _np_steps(a0, a1, 1)
            r = ((b0.astype(np.float64) * INV).astype(np.float32) * cum[-1]).astype(np.float32)
            k = np.searchsorted(cum, r, side="right")
            allowed = np.array([n in want["mode"] for n in names] + [False])
            ok &= (prob > x) & allowed[np.minimum(k, len(names))]
        if want.get("primary") is not None or want.get("secondary") is not None:
            p0, p1 = _np_steps(s0, s1, 100)
            a, _ = _np_steps(p0, p1, 1)
            b, q1 = _np_steps(a, _, 1)
            prim = ((b >> sh) + (a >> sh) * np.uint64(8)).astype(np.int64)
            if want.get("primary") is not None:
                ok &= np.isin(prim, list(want["primary"]))
            if want.get("secondary") is not None:
                c, _ = _np_steps(b, q1, 1)
                d, _ = _np_steps(c, _, 1)
                sec = ((d >> sh) + (c >> sh) * np.uint64(8)).astype(np.int64)
                ok &= np.isin(sec, list(want["secondary"])) | np.isin((sec + 63) % 64, list(want["secondary"]))
        if want.get("undercoat") is not None:
            u0, u1 = _np_steps(s0, s1, 200)
            a, _ = _np_steps(u0, u1, 1)
            b, _ = _np_steps(a, _, 1)
            ok &= np.isin(((b >> sh) + (a >> sh) * np.uint64(8)).astype(np.int64), list(want["undercoat"]))
    return ok


def look_matches(seed, want):
    keys = look_keys(seed)
    return all(v is None or keys[k] in v for k, v in want.items() if k in LOOK_KEYS and v)


def body_shows(seed, ship):
    """Whether a body-colour search can trust this seed for `ship`.

    A tool draws the body colour only through a Unique layer, and its trim material carries that
    layer. A tool trimmed with the alternative trim draws no body colour at all, so a body search
    must not return it. Ships the body colour is not offered on are taken as they come.
    """
    if "Unique" not in paint_alts_for(ship):
        return True
    return any(t["alt"] == "Unique" and t["rgb"] for t in ship_look(seed, ship)["textures"])
