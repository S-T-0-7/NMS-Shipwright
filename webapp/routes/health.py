"""Health checks and pointing the tool at the installed game."""
from __future__ import annotations

import lzma
import os
import zipfile

from flask import Blueprint, Response, jsonify, request

from nms_procgen import filepack, model3d, textures
from nms_save import extras, gamefiles, gamepath, gameversion, items, locator, quests

from webapp.common import body, open_save

bp = Blueprint("health", __name__)


def _check(name, need, fn):
    """Run one health check; never raises."""
    try:
        return {"name": name, "needed_for": need, "ok": True, "detail": fn()}
    except Exception as e:
        return {"name": name, "needed_for": need, "ok": False, "detail": f"{type(e).__name__}: {e}"}


def _layouts_note():
    """Say where the class layouts came from: NMS.exe itself, or the copy stored with the tool."""
    from nms_save import gamemeta
    meta = gamemeta.exe_meta()
    where = ("read from NMS.exe" if isinstance(meta, gamemeta.ExeMeta)
             else "from the stored copy (NMS.exe cannot be read here)")
    return f"{len(meta.layout('cGcProductData').fields)} fields {where}"


def _save_format():
    """Read the newest save and confirm the fields the tool relies on are still there."""
    saves = locator.find_saves()
    if not saves:
        return "no saves to check"
    r = open_save(saves[0].path).readable
    ps = r["BaseContext"]["PlayerStateData"]
    need = ("ShipOwnership", "Inventory", "Multitools", "KnownProducts", "MissionProgress", "Units")
    missing = [k for k in need if k not in ps]
    if missing:
        raise gameversion.GameDataError(f"the save no longer has {', '.join(missing)} -- "
                                        "No Man's Sky changed its save format")
    odd = [k for k in ps if len(k) <= 3 and not k.isalpha()]
    return f"{len(ps)} fields, all known" if not odd else f"{len(ps)} fields, {len(odd)} unknown to this version"


def _gen_addresses():
    """Where the ship generator lives in this NMS.exe, and how sure we are of it."""
    from nms_procgen.exeaddr import resolve
    a = resolve()
    loose = a.get("drift") or {}
    note = ("" if not loose else
            " -- not matched the usual way, probably after a game patch (%s); worth re-checking a "
            "generated ship against the game" % ", ".join("%s: %s" % kv for kv in sorted(loose.items())))
    return "build %s, %d addresses%s" % (a["build"][0], len(a), note)


def health(deep=False):
    from nms_procgen import model3d
    state = _check("Game install", "everything", lambda: f"{gamepath.require()} -- build "
                                                         f"{gameversion.build_id()['exe'][0]} bytes, "
                                                         f"{gameversion.build_id()['paks']} archives")
    checks = [state,
              _check("Game code layouts", "quests, items, 3D models", _layouts_note),
              _check("Item tables", "inventory, unlocks", lambda: f"{len(items.catalogue())} items"),
              _check("Language text", "quest and item names", lambda: f"{len(quests.strings())} lines"),
              _check("Quest tables", "quest skipping", lambda: f"{len(quests.missions())} quests"),
              _check("Recipes and rewards", "unlocks", lambda: f"{len(extras.recipes())} recipes, "
                                                               f"{len(extras.shop_specials())} shop items"),
              _check("Ship generator addresses", "Find in game, system lookup", _gen_addresses),
              _check("Save files", "everything", lambda: f"{len(locator.find_saves())} saves found"),
              _check("Save format", "everything", _save_format)]
    if deep:
        from nms_procgen import systemgen

        def one_system():
            with systemgen.borrow() as sg:
                return "%d ships in one system" % len(sg.system(0xBE0008220992)["ships"])

        def colours():
            return textures.ship_look("0x8BA812880CFAAA1C", "fighter")["colours"]["primary"]["index"] and "ok"

        def triangles():
            groups = model3d.ship_model("0x1", "fighter")["groups"].values()
            return "%d triangles" % (sum(len(g[3]) for g in groups) // 3)

        checks += [_check("Ship generator", "Find in game, system lookup", one_system),
                   _check("Ship colours", "colours and finish", colours),
                   _check("3D models", "ship viewer", triangles)]
    try:
        build = gameversion.check()
    except Exception:  # no game found yet: the page still needs to load, to offer the folder picker
        build = {"build": {"exe": [0, 0], "paks": 0}, "changed": False, "first_run": True}
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "build": build["build"],
            "nms_dir": gamepath.find(), "game_copy": filepack.installed_at(),
            "updated": build["changed"], "first_run": build["first_run"], "deep": deep}

try:  # at start-up, drop anything cached from an older game build
    gameversion.check()
except Exception as _e:  # reported by /api/health instead
    pass


@bp.route("/api/health")
def api_health():
    return jsonify(health(request.args.get("deep") == "1"))


@bp.route("/api/gamedir", methods=["POST"])
def api_gamedir():
    """Point the tool at the player's No Man's Sky folder (when it was not found on its own)."""
    folder = gamepath.save_dir(body().get("path", ""))
    gameversion.refresh(everything=True)  # anything read from the old guess is wrong
    from nms_procgen import systemgen
    from webapp.routes.designer import models_forget
    models_forget()
    systemgen.forget()
    return jsonify({"ok": True, "nms_dir": folder, "health": health(False)})


def _forget_game_copy():
    """Drop what was read before the copy changed, so the next read sees the one just imported."""
    from nms_procgen import mbin, shiptex, systemgen
    from webapp.routes.designer import models_forget
    for mod in (mbin, textures, model3d, shiptex):
        for fn in vars(mod).values():
            if hasattr(fn, "cache_clear"):
                fn.cache_clear()
    models_forget()
    systemgen.forget()


@bp.route("/api/gamecopy", methods=["POST"])
def api_gamecopy():
    """Import a game copy made on a PC where the game's files can be read, for a PC where they cannot."""
    path = str(body().get("path") or "").strip()
    if not path:
        raise ValueError("Choose the game copy file first.")
    try:
        filepack.install(path, dest=os.path.join(gamefiles.CACHE, "filepack.zip"))
    except (OSError, KeyError, zipfile.BadZipFile, lzma.LZMAError) as e:
        raise ValueError(f"{path} is not a game copy this tool can read: {e}") from e
    _forget_game_copy()
    return jsonify({"ok": True, "game_copy": filepack.installed_at(), "health": health(False)})


@bp.route("/api/health/refresh", methods=["POST"])
def api_health_refresh():
    """Throw away the copies of game files and read them again (after a game update)."""
    gameversion.refresh(everything=bool(body().get("everything", True)))
    from nms_procgen import systemgen
    from webapp.routes.designer import models_forget
    models_forget()
    systemgen.forget()
    return jsonify(health(False))


@bp.route("/favicon.ico")
def favicon():
    return Response(status=204)
