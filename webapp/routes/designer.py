"""Part tree, seed search and saved designs."""
from __future__ import annotations

import collections
import functools
import glob
import hashlib
import json
import os
import re
import threading
import uuid
import zlib

from flask import Blueprint, Response, jsonify, request

from nms_procgen import model3d, ROOTS, explain, load_descriptor, ref_to_descriptor, textures
from nms_procgen.fastsearch import fast_search, measure
from nms_save import gamefiles, gameversion, player, save, ships, shipped
from webapp.version import VERSION

from webapp.common import (GameRunning, JOBS, NO_SEED_LOOK, ROOT, SHIP_LABELS,
                           TOOL_NAMED_BY_GAME, TOOLS, body, choices_in, game_running, group_label, limit_seconds,
                           model_filename, open_save, option_label, parse_look, part_names,
                           ship_alias, tool_type_name, write)

bp = Blueprint("designer", __name__)


@bp.route("/api/parts")
def api_parts():
    ship, seed = request.args.get("ship", "fighter"), request.args.get("seed", "0x0")
    kind = ship if ship in ROOTS else ship_alias(ship) or ""
    names = part_names(kind)
    out = {"parts": [{"depth": d, "group": g, "group_label": group_label(names, g), "id": pid,
                      "name": option_label(names, g, pid), "label": label,
                      "choices": len(alts) + 1} for d, g, pid, alts, label in explain(seed, ship)]}
    if kind in TOOLS:   # what this seed grew: a rifle, an Experimental, a staff
        out["type"] = tool_type_name(model_filename_for_tool(kind), seed)
    return jsonify(out)


@bp.route("/api/texture")
def api_texture():
    """One of the game's texture files: the DDS as the game has it, which the viewer uploads as it is,
    or, from a stored copy on a locked install, an AVIF of the same colour map for the browser to decode.

    The browser holds on to these: a ship wants a couple of dozen of them and they run to most
    of a megabyte each. They are only ever re-read when the game itself is updated, which the
    build stamp in the tag takes care of.
    """
    from nms_procgen import shiptex
    path = (request.args.get("path") or "").upper().replace("\\", "/")
    if not path.startswith("TEXTURES/") or ".." in path:
        return {"ok": False, "error": "not a texture path"}, 400
    data = shiptex.blob(path)
    if data is None:
        return {"ok": False, "error": "no such texture"}, 404
    tag = '"%x-%d"' % (zlib.crc32(path.encode()), len(data))   # stable across restarts
    if request.headers.get("If-None-Match") == tag:
        return Response(status=304, headers={"ETag": tag, "Cache-Control": "no-cache"})
    return Response(data, mimetype=_texture_type(data),
                    headers={"ETag": tag, "Cache-Control": "no-cache"})


def _texture_type(data: bytes) -> str:
    """The content type of one texture: a DDS from the archives, or an AVIF from the stored copy."""
    if data[:4] == b"DDS ":
        return "image/vnd-ms.dds"
    if data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return "application/octet-stream"


# ---- the ship cache ---------------------------------------------------------------------------
# One packed ship is a few megabytes and the best part of a second to build, and the page asks for
# the same one more than once: the card picture and the big viewer both want it, a seed found in a
# search turns up again in the Designer, and Fly/Land flips between two models of the one ship. So
# the bytes are kept and tagged, and the browser is told to revalidate instead of refetch -- a
# repeat costs a 304 rather than a megabyte and a rebuild. Keyed on the installed build as well as
# the request, so a cached ship cannot outlive the game files it was made from.
MODEL_CACHE_BYTES = 64 << 20           # a dozen or so ships; evicted oldest-first. The browser
#  keeps its own copy, so this is here for the repeat the browser cannot answer and for the two
#  requests that arrive together -- not to hold every ship the session has ever drawn.
_models: "collections.OrderedDict[str, bytes]" = collections.OrderedDict()
_models_held = 0
_models_lock = threading.Lock()
_building: dict = {}                   # key -> Event, so the same ship is only ever built once


def _build_tag() -> str:
    #  The app's own version is in here as well as the game's. A cached model must not outlive
    #  the code that built it either: a release that changes what gets drawn -- a part that used
    #  to be drawn and should not be, say -- would otherwise go unnoticed by every browser still
    #  holding yesterday's copy, until the game itself was next patched.
    try:
        b = gameversion.check()["build"]
        return "%s.%d.%d.%d" % (VERSION, b["exe"][0], b["exe"][1], b["paks"])
    except Exception:       # no game found: the cache still works, it just has nothing to pin to
        return VERSION


def _model_cached(key):
    with _models_lock:
        data = _models.get(key)
        if data is not None:
            _models.move_to_end(key)
        return data


def _model_keep(key, data):
    global _models_held
    with _models_lock:
        if key in _models:
            return
        _models[key] = data
        _models_held += len(data)
        while _models_held > MODEL_CACHE_BYTES and len(_models) > 1:
            _models_held -= len(_models.popitem(last=False)[1])


def _model_bytes(key, build):
    """The packed ship for this request, built once however many ask for it at the same moment."""
    data = _model_cached(key)
    if data is not None:
        return data
    with _models_lock:
        wait = _building.get(key)
        if wait is None:
            _building[key] = mine = threading.Event()
    if wait is not None:                    # somebody else is building this one; take theirs
        wait.wait(timeout=60)
        return _model_cached(key) or build()
    try:
        data = build()
        _model_keep(key, data)
        return data
    finally:
        with _models_lock:
            _building.pop(key, None)
        mine.set()


def models_forget():
    """Drop every cached ship (after a game update, or when the game folder moves)."""
    global _models_held
    with _models_lock:
        _models.clear()
        _models_held = 0


@bp.route("/api/model")
def api_model():
    """3D model (model3d.pack binary) of a seed, or of ?parts=id,id,... from the Designer."""
    a = request.args
    key = _build_tag() + "?" + request.query_string.decode("utf-8", "replace")
    tag = '"m%s"' % hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    cache = {"ETag": tag, "Cache-Control": "no-cache"}   # no-cache = keep it, but ask me first
    if request.headers.get("If-None-Match") == tag:
        return Response(status=304, headers=cache)
    held = _model_cached(key)
    if held is not None:
        return Response(held, mimetype="application/octet-stream", headers=cache)
    ship = a.get("ship", "fighter")
    if ship not in ROOTS and ship not in model3d.SPECIAL_SCENES:
        raise ValueError(f"unknown ship type {ship!r}")
    parts = [p for p in a.get("parts", "").split(",") if p] if "parts" in a else None
    seed = a.get("seed") or "0x0"
    colours = {}
    #  Half the multi-tools the game builds are not coloured by their seed at all: their
    #  materials carry no palette, so whatever seed grew them they come out the same. Sending
    #  a colour for those painted a tool the game never paints -- an Atlantid tool in whatever
    #  red or green the seed happened to draw. They are left to the viewer's own greys, which
    #  is as close as this gets to the fixed texture underneath.
    unpainted = ship in TOOLS and not textures.seed_paints(ship)
    if parts is None and not unpainted and ship not in NO_SEED_LOOK and ship not in model3d.SPECIAL_SCENES:
        try:
            cols = textures.ship_look(seed, ship)["colours"]
            colours = {"paint": cols["primary"]["rgb"], "secondary": cols["secondary"]["rgb"],
                       "dark": cols["undercoat"]["rgb"]}
        except Exception:  # colours are a bonus; the shape still shows
            pass
        try:  # an interceptor's body is its overlay sheet, not its palette
            born = textures.overlay_colour(seed, ship)
            if born:
                colours["paint"] = born
        except Exception:
            pass
    #  A ship's body takes Paint/Primary. A multi-tool's body is read off its own texture picks
    #  instead, because it is not always Primary: a standard tool's body is Paint/Unique, but the
    #  starter (pristine) tool has no Unique slot and draws its body from the BASE layer of its
    #  body material, which is Paint/Alternative1. Primary is only the overlay sheet on that tool,
    #  so taking Primary -- the ship rule -- paints the whole body the overlay's colour, green
    #  where the body is really orange. So: use Unique if the tool has it, else the base coat of
    #  the body material (the BASE Paint layer that is not a trim or a decal sheet).
    if ship in TOOLS and colours:
        try:
            picks = textures.ship_look(seed, ship)["textures"]
            unique = next((t["rgb"] for t in picks
                           if t["palette"] == "Paint" and t["alt"] == "Unique" and t["rgb"]), None)
            if unique:
                colours["paint"] = unique
            else:
                base = next((t["rgb"] for t in picks
                             if t["layer"] == "BASE" and t["palette"] == "Paint" and t["rgb"]
                             and "TRIM" not in str(t["list"]).upper()
                             and "DECAL" not in str(t["list"]).upper()), None)
                if base:
                    #  The base coat sits under an overlay sheet in game that mutes it a shade
                    #  (and the viewer lifts a lit surface besides), so the raw swatch reads too
                    #  bright. Knocking it back a fifth lands it on the deeper orange the body
                    #  really wears, without inventing a colour off the palette.
                    colours["paint"] = [c * 0.8 for c in base]
        except Exception:   # colours are a bonus; the shape still shows
            pass
        #  The cap over the top of the shell is a decal sheet sitting on the bodywork, so in game
        #  it wears the body's paint, not the dark panel-line grey a ship's decals get. Left on the
        #  default it capped the tool in black; point it at the body colour so the top reads orange
        #  with the sheet's panel lines showing through.
        colours["decal"] = colours.get("paint")
    for k in ("paint", "secondary", "dark"):
        if a.get(k):
            h = a[k].lstrip("#")
            colours[k] = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    # Painting an overlay-1 interceptor does nothing to its body in game, so it does nothing here.
    # Option 1 is the one every test agrees on; whether 3 takes paint is still in dispute, so the
    # preview lets it through rather than acting on the unsettled half.
    try:
        if colours.get("paint") and ship == "sentinel" and textures.overlay_of(seed) == "1":
            colours["paint"] = textures.overlay_colour(seed, ship) or colours["paint"]
    except Exception:
        pass
    data = _model_bytes(key, lambda: model3d.pack(
        model3d.ship_model(seed, ship, parts, a.get("fill") == "1", a.get("pose") == "flight"), colours))
    return Response(data, mimetype="application/octet-stream", headers=cache)


#  These generate like any other ship and the part tree works for them, but none of them goes in
#  a ship slot, so the Designer -- which ends in "put this in slot N" -- does not offer them. A
#  freighter is built on the Fleet page and a multi-tool on the Multi-tools page, each ending in
#  the thing it really does. The tree, preview and seed search still take them; only this list
#  leaves them out.
def model_filename_for_tool(kind):
    from nms_save.extras import TOOL_MODELS
    return TOOL_MODELS[kind]


FREIGHTERS = ("freighter", "capital_freighter")
NOT_FLOWN = FREIGHTERS + tuple(TOOLS)
#  The second sentinel model is left out of the list to choose from: its scene is a different
#  file but draws the same shape as the first, down to the last vertex and the same textures,
#  so offering both would be offering the same tool twice. A save already holding it is still
#  named and drawn.
TOOL_CHOICES = tuple(t for t in TOOLS if t != "sentinel_tool_b")


@bp.route("/api/design/types")
def api_design_types():
    return jsonify([{"ship": k, "label": SHIP_LABELS.get(k, k)} for k in ROOTS if k not in NOT_FLOWN])


@bp.route("/api/freighter/types")
def api_freighter_types():
    return jsonify([{"ship": k, "label": SHIP_LABELS.get(k, k)} for k in FREIGHTERS])


#  The colour rows a tool can be searched for, and the paint slot each one is. "body" is the
#  palette's fourth colour, which is what a tool's trim material is drawn in.
TOOL_COLOUR_ROWS = (("body", "Unique"), ("primary", "Primary"), ("secondary", "Alternative1"))


def _tool_facts(kind):
    """(choices, painted, colour slots) for one multi-tool: from the game while its archives can be
    read, and from the copy shipped with the tool while they are locked."""
    try:
        painted = textures.seed_paints(kind)
        #  Which colour rows to offer: the slots of the paint palette this one is really drawn
        #  in. A standard tool's body is Unique and its base plate Primary and Alternative1; a
        #  staff has no Unique at all, so offering it would be offering a colour that paints
        #  nothing.
        return choices_in(kind), painted, (textures.paint_alts_for(kind) if painted else frozenset())
    except shipped.UNREADABLE:
        copy = (shipped.section("multitool_types") or {}).get(kind)
        if copy is None:
            raise
        return copy["choices"], copy["painted"], frozenset(copy["alts"])


@bp.route("/api/multitool/types")
def api_multitool_types():
    """Every multi-tool the game builds: what it is called, the model it is, and whether there
    is anything in it to design. Two of them have parts to choose from; the rest are one shape
    each, so a seed only changes their colours."""
    from nms_save import extras
    out = []
    for k in TOOL_CHOICES:
        n, painted, alts = _tool_facts(k)
        out.append({"ship": k, "label": SHIP_LABELS.get(k, k), "model": extras.TOOL_MODELS[k],
                    "designable": bool(n), "choices": n, "game_name": k in TOOL_NAMED_BY_GAME,
                    "painted": painted,
                    "colours": [r for r, alt in TOOL_COLOUR_ROWS if alt in alts]})
    return jsonify(out)

@functools.lru_cache(maxsize=None)
def design_tree(ship):
    """The part tree for the Designer. Each option carries the weight the game gives it when
    picking, so the page can work out how rare a design is (a "xRARE" option weighs 1, not 20)."""
    from nms_procgen.generator import option_weight
    names = part_names(ship)

    def groups(gs):
        out = []
        for g in gs:
            opts = []
            for o in g["opts"]:
                kids = [grp for k in o["kids"] for grp in groups(k)]
                for r in o["refs"]:
                    p = ref_to_descriptor(r)
                    if p:
                        kids += groups(load_descriptor(p))
                opts.append({"id": o["id"], "name": option_label(names, g["type"], o["id"]),
                             "children": kids, "weight": option_weight(o)})
            out.append({"type": g["type"], "label": group_label(names, g["type"]), "options": opts})
        return out

    return groups(load_descriptor(ROOTS[ship]))  # relative to wherever the part data lives


@bp.route("/api/design/tree")
def api_design_tree():
    return jsonify(design_tree(request.args.get("ship", "sentinel")))


HEX = lambda rgb: "#" + "".join(f"{round(float(v) * 255):02x}" for v in rgb[:3])


@bp.route("/api/look")
def api_look():
    ship, seed = request.args.get("ship", ""), request.args.get("seed", "")
    if ship not in ROOTS:
        raise ValueError(f"unknown ship type {ship!r}")
    if ship in NO_SEED_LOOK:
        return jsonify({"seed_driven": False})
    look = textures.ship_look(seed, ship)
    return jsonify({"seed_driven": True, **look, "keys": textures.look_keys(seed)})


@bp.route("/api/look/options")
def api_look_options():
    pals = textures.palettes()
    return jsonify({"modes": textures.mode_names(), "no_seed_look": sorted(NO_SEED_LOOK),
                    "paint": [HEX(c) for c in pals[textures.PAINT][0]],
                    "undercoat": [HEX(c) for c in pals[textures.UNDERCOAT][0]]})


# What the Designer's colour choice asks the search for. "Pure black" is the overlay that
# draws with the darkest of the four sheets: every interceptor watched in game wearing it has
# come out black whatever its seed, which is where the black ones people hunt for come from.
COLOUR_CHOICES = {"": {}, "paintable": {"paintable": True}, "black": {"overlay": ["3"]}}


def run_job(job, ship, want, n, seconds, look=None, colour=""):
    try:
        for seed, parts in fast_search(ship, want, (), n, time_limit=seconds, stats=job["stats"],
                                       should_stop=lambda: job["cancel"], look=look, workers=0,
                                       **COLOUR_CHOICES.get(colour, {})):
            # Which of these seeds can be painted is worth knowing before picking one: an
            # interceptor whose hull comes from its seed is a fine ship and a dead end for anyone
            # who wanted it in their own colours.
            job["results"].append({"seed": f"0x{seed:016X}", "parts": [p for _, p in parts],
                                   "paints": textures.hull_takes_paint(seed, ship),
                                   "look": textures.look_keys(seed) if ship not in NO_SEED_LOOK else None})
        job["status"] = "cancelled" if job["cancel"] else "done"
    except Exception as e:  # reported to the UI
        job["status"], job["error"] = "error", str(e)


DESIGN_DIRS = [str(ROOT / "nms_procgen" / "designs"),
               os.path.join(gamefiles.CACHE, "designs")]  # the ones that ship with the app, then your own


def read_designs():
    """Saved part lists: [{id, name, ship, notes, want, avoid, seeds, mine}]."""
    out = {}
    for i, folder in enumerate(DESIGN_DIRS):
        for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
            try:
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
            key = os.path.splitext(os.path.basename(path))[0]
            out[key] = {"id": key, "name": d.get("name") or key.replace("_", " ").title(),
                        "ship": d.get("ship", "sentinel"), "notes": d.get("notes", ""),
                        "want": d.get("want", []), "avoid": d.get("avoid", []),
                        "seeds": d.get("found_seeds", d.get("seeds", [])), "mine": i == 1}
    return sorted(out.values(), key=lambda d: (d["mine"], d["name"].lower()))


@bp.route("/api/designs", methods=["GET", "POST"])
def api_designs():
    if request.method == "GET":
        return jsonify(read_designs())
    b = body()
    name = (b.get("name") or "").strip()
    if not name:
        raise ValueError("give the design a name")
    if b.get("ship") not in ROOTS:
        raise ValueError("pick a ship type first")
    key = save_design(clean_design({"name": name, "ship": b["ship"], "notes": b.get("notes", ""),
                                      "want": b.get("want", []), "avoid": b.get("avoid", []),
                                      "found_seeds": b.get("seeds", [])}))
    return jsonify({"ok": True, "id": key, "designs": read_designs()})


def find_design(key):
    d = next((x for x in read_designs() if x["id"] == key), None)
    if not d:
        raise ValueError(f"no saved design called {key!r}")
    return d


def clean_design(data):
    """Check a design (from a file or the page) before it is saved or used."""
    if not isinstance(data, dict):
        raise ValueError("that is not a design file")
    ship = data.get("ship")
    if ship not in ROOTS:
        raise ValueError(f"the design is for an unknown ship type ({ship!r})")
    from nms_procgen.generator import all_parts
    known = {p for ps in all_parts(ship).values() for p in ps}
    want = [str(p).upper() for p in data.get("want", [])]
    unknown = [p for p in want if p not in known]
    if unknown:
        raise ValueError(f"these parts do not exist for a {ship} in this game version: {', '.join(unknown[:6])}")
    if not want:
        raise ValueError("the design has no parts")
    seeds = []
    for x in data.get("found_seeds", data.get("seeds", [])) or []:
        try:
            seeds.append(f"0x{int(str(x), 0) & (1 << 64) - 1:016X}")
        except ValueError:
            pass
    name = str(data.get("name") or "Imported design").strip()[:60]
    return {"name": name, "ship": ship, "notes": str(data.get("notes", ""))[:2000], "want": want,
            "avoid": [str(p).upper() for p in data.get("avoid", [])], "found_seeds": seeds}


def save_design(d):
    key = re.sub(r"[^a-z0-9]+", "_", d["name"].lower()).strip("_") or "design"
    os.makedirs(DESIGN_DIRS[1], exist_ok=True)
    with open(os.path.join(DESIGN_DIRS[1], key + ".json"), "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    return key


@bp.route("/api/designs/<key>/file")
def api_design_file(key):
    """The design as a file you can keep or share."""
    d = find_design(key)
    data = {"name": d["name"], "ship": d["ship"], "notes": d["notes"], "want": d["want"], "avoid": d["avoid"],
            "found_seeds": d["seeds"], "made_with": "NMS Shipwright"}
    return jsonify({"ok": True, "filename": f"{key}.nmsdesign.json", "text": json.dumps(data, indent=1)})


@bp.route("/api/designs/import", methods=["POST"])
def api_design_import():
    b = body()
    try:
        data = json.loads(b.get("text", ""))
    except ValueError:
        raise ValueError("that file is not a design (not JSON)") from None
    d = clean_design(data)
    return jsonify({"ok": True, "id": save_design(d), "name": d["name"], "designs": read_designs()})


def matching_seed(ship, want, seeds):
    """First saved seed that really builds the design in this game version."""
    from nms_procgen.generator import part_ids
    for seed in seeds:
        if set(want) <= set(part_ids(int(seed, 16), ship)):
            return seed
    return None


def put_design(path, ship, want, seed, slot, name):
    """Write one design's seed into a ship slot ("new" = the first empty slot)."""
    opened = open_save(path)
    r = opened.readable
    owned = r["BaseContext"]["PlayerStateData"]["ShipOwnership"]
    filename = model_filename(ship)
    if slot == "new":
        empty = [i for i, e in enumerate(owned) if not e.get("Resource", {}).get("Filename")]
        if not empty:
            raise ValueError("no empty ship slot in this save -- pick one of your ships to replace instead")
        slot = empty[0]
        ships.create_ship(r, slot, filename, seed, name[:64], player.primary_ship(r))
        what = f"new ship in slot {slot}"
    else:
        slot = int(slot)
        if not owned[slot].get("Resource", {}).get("Filename"):
            raise ValueError(f"slot {slot} is empty")
        current = ship_alias(owned[slot]["Resource"]["Filename"])
        if current == ship:
            ships.set_ship_seed(r, slot, seed)
        else:
            ships.set_ship_model(r, slot, filename, seed)
        what = f"slot {slot}"
    backup = write(opened)
    # Read the file back: the change must really be in the save the game will load. Only the
    # ship list is converted -- the rest of the save is no part of the question, and renaming
    # all of it doubled what an edit cost.
    owned_now = save.read_branch(path, *ships.SHIP_PATH) or []
    fresh = {"BaseContext": {"PlayerStateData": {"ShipOwnership": owned_now}}}
    check = next((x for x in ships.list_ships(fresh) if x.index == slot), None)
    if not check or ship_alias(check.filename) != ship or int(str(check.seed), 16) != int(seed, 16):
        raise RuntimeError(f"the save was written but slot {slot} does not read back as this ship -- "
                           f"restore the backup {os.path.basename(backup or '')} and report this")
    from webapp.routes.ships import ship_list
    return {"slot": slot, "seed": seed, "what": what, "backup": backup,
            "file": os.path.basename(path), "fleet": ship_list(r)}


def run_install(job, path, design, slot, seconds):
    try:
        ship, want = design["ship"], design["want"]
        seed = matching_seed(ship, want, design.get("seeds") or design.get("found_seeds") or [])
        if not seed:
            job["phase"] = "searching"
            for s, _parts in fast_search(ship, want, design.get("avoid", ()), 1, time_limit=seconds,
                                         stats=job["stats"], should_stop=lambda: job["cancel"], workers=0):
                seed = f"0x{s:016X}"
                break
        if job["cancel"]:
            job["status"] = "cancelled"
            return
        if not seed:
            raise ValueError(f"no seed with all {len(want)} parts turned up in {seconds} s. This design is rare: "
                             "give it more time, or set a few details back to Any and save it again.")
        job["phase"] = "writing"
        job["result"] = put_design(path, ship, want, seed, slot, design.get("name", ""))
        job["status"] = "done"
    except Exception as e:  # shown in the page
        job["status"], job["error"] = "error", str(e)


@bp.route("/api/ship/put", methods=["POST"])
def api_ship_put():
    """Put one exact seed into the save: a new ship slot, or replace a slot (changing its ship type if needed)."""
    b = body()
    ship = b.get("ship")
    if ship not in ROOTS:
        raise ValueError(f"unknown ship type {ship!r}")
    if game_running(fresh=True):   # about to write: do not trust a cached answer
        raise GameRunning("No Man's Sky is running -- quit the game first, or it will overwrite this change.")
    seed = f"0x{int(str(b['seed']), 16) & (1 << 64) - 1:016X}"
    return jsonify({"ok": True, **put_design(b.get("path"), ship, None, seed, b.get("slot", "new"),
                                              b.get("name") or SHIP_LABELS.get(ship, ship))})


@bp.route("/api/designs/install", methods=["POST"])
def api_design_install():
    """Put a design into the save: a saved seed if one still matches, otherwise a quick search first."""
    b = body()
    if game_running(fresh=True):   # about to write: do not trust a cached answer
        raise GameRunning("No Man's Sky is running -- quit the game first, or it will overwrite this change.")
    design = find_design(b["id"]) if b.get("id") else dict(clean_design(b.get("design") or {}))
    if "seeds" not in design:
        design["seeds"] = design.get("found_seeds", [])
    open_save(b.get("path"))  # fail early on a bad path
    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = job = {"status": "running", "phase": "checking", "results": [], "stats": {}, "cancel": False,
                          "error": None, "kind": "install", "result": None, "ship": design["ship"]}
    threading.Thread(target=run_install, args=(job, b.get("path"), design, b.get("slot", "new"),
                                               limit_seconds(b)), daemon=True).start()
    return jsonify({"ok": True, "job": job_id})


@bp.route("/api/designs/<key>", methods=["DELETE"])
def api_design_delete(key):
    path = os.path.join(DESIGN_DIRS[1], os.path.basename(key) + ".json")
    if not os.path.exists(path):
        raise ValueError("that design is built in and cannot be deleted")
    os.remove(path)
    return jsonify({"ok": True, "designs": read_designs()})


@bp.route("/api/design/search", methods=["POST"])
def api_design_search():
    b = body()
    ship = b.get("ship", "sentinel")
    if ship not in ROOTS:
        raise ValueError(f"unknown ship type {ship!r}")
    look = parse_look(b.get("look")) if ship not in NO_SEED_LOOK else {}
    want = list(b.get("want", []))
    if not want and not look:
        raise ValueError("Pick at least one part or colour first.")
    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = job = {"status": "running", "results": [], "stats": {}, "cancel": False, "error": None,
                          "ship": ship}
    threading.Thread(target=run_job, args=(job, ship, want, max(1, min(int(b.get("n", 5)), 50)),
                                           limit_seconds(b), look, str(b.get("colour", ""))),
                     daemon=True).start()
    return jsonify({"ok": True, "job": job_id})


@bp.route("/api/design/odds", methods=["POST"])
def api_design_odds():
    """One in how many seeds really is this design, sampled instead of multiplied out.

    Multiplying the groups' weights answers for parts and cannot answer for a colour, because
    the 2 come off one random stream: black is 1 interceptor in 4 whatever cockpit you pin,
    and 1 in 12 under a Stringer top flap, of which every single one is a Cylon cockpit. A
    user searched 100 billion seeds for a Wide cockpit in black on a quote of 1 in 13,824.
    """
    b = body()
    ship = b.get("ship", "sentinel")
    if ship not in ROOTS:
        raise ValueError(f"unknown ship type {ship!r}")
    blind = ship in NO_SEED_LOOK
    look = {} if blind else parse_look(b.get("look"))
    colour = "" if blind else str(b.get("colour", ""))
    return jsonify(measure(ship, list(b.get("want", [])), look=look,
                           **COLOUR_CHOICES.get(colour, {})))


@bp.route("/api/jobs/<job_id>")
def api_job(job_id):
    job = JOBS.get(job_id)
    if not job:
        raise ValueError("unknown job")
    return jsonify({"status": job["status"], "results": job["results"], "error": job["error"],
                    "tested": job["stats"].get("tested", 0), "seconds": job["stats"].get("seconds", 0),
                    "regions": job["stats"].get("regions", 0), "total_regions": job["stats"].get("total_regions", 0),
                    "wrong_colour": job["stats"].get("wrong_colour", 0),
                    "phase": job.get("phase"), "result": job.get("result")})


@bp.route("/api/jobs/<job_id>/cancel", methods=["POST"])
def api_job_cancel(job_id):
    if job_id in JOBS:
        JOBS[job_id]["cancel"] = True
    return jsonify({"ok": True})
