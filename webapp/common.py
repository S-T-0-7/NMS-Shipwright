"""Shared pieces the route modules use: paths, labels, opening and writing saves, the job list."""
from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from flask import request


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nms_procgen import ROOTS, textures  # noqa: E402
from nms_procgen.generator import TOOLS, choices_in  # noqa: E402,F401
from nms_save import gamefiles, gamepath, gameversion, items, quests, save  # noqa: E402


STATIC = os.path.join(os.path.dirname(__file__), "static")


SHIP_LABELS = {"fighter": "Fighter", "hauler": "Hauler", "explorer": "Explorer", "shuttle": "Shuttle",
               "exotic": "Exotic", "living": "Living Ship", "solar": "Solar", "sentinel": "Sentinel",
               "freighter": "Freighter", "capital_freighter": "Capital Freighter"}

#  What the game calls each kind of multi-tool. The first eight words are the game's own: it keeps
#  a label for every type of tool it can hand you, and these are those labels read out of its
#  language files -- Pistol and Rifle (BASESTATS_PISTOL_L, _RIFLE_L), Experimental (_PRISTINE_L),
#  Alien (_ALIEN_L), Exotic (_ROYAL_L), Sentinel (_ROBOGUN_L), Atlantid (_ATLASGUN_L) and Voltaic
#  Staff (_STAFFGUN_L), in that order, which is the order the game's own switch puts them in.
#
#  The game has no word of its own for the rest -- expedition pieces, props and the staffs the
#  Autophage carry -- so those are named after the model file they are, and the page says so.
TOOL_LABELS = {"multitool": "Multi-Tool", "staff": "Voltaic Staff",
               "atlantid": "Atlantid Multi-Tool", "sentinel_tool": "Sentinel Multi-Tool",
               "sentinel_tool_b": "Sentinel Multi-Tool (second model)",
               "exotic_tool": "Exotic Multi-Tool", "swarm_tool": "Swarm Multi-Tool",
               "retro_tool": "Retro Multi-Tool", "grub_cannon": "Grub Cannon",
               "staff_atlantid": "Atlantid Staff", "staff_bone": "Bone Staff",
               "staff_ruin": "Ruin Staff", "staff_npc": "NPC Staff",
               "fishing_rod": "Fishing Rod", "gravity_gun": "Gravity Gun",
               "switch_tool": "Switch Multi-Tool"}
#  The ones the game names itself; the others are named after their model file.
TOOL_NAMED_BY_GAME = frozenset({"multitool", "staff", "atlantid", "sentinel_tool",
                                "sentinel_tool_b", "exotic_tool"})
SHIP_LABELS.update(TOOL_LABELS)

#  Models a ship slot can hold. Tools are held, not flown: offering one here let a fighter be
#  turned into a multi-tool, which is not something the game would ever write.
SHIP_MODELS = {k: "MODELS/" + v[len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")
               for k, v in ROOTS.items()
               if k not in ("freighter", "capital_freighter") and k not in TOOLS}


SPECIAL_SHIPS = {}
_special_dir = ROOT / "data" / "special_ships"
if _special_dir.exists():
    for _f in sorted(_special_dir.glob("*.json")):
        with open(_f, encoding="utf-8") as _sf:
            _entry = json.load(_sf)
        SPECIAL_SHIPS[_f.stem] = {"label": _entry.get("Name") or _f.stem, "entry": _entry}


with open(ROOT / "data" / "palettes" / "customisation.json") as _f:
    PALETTES = {k: v["colours"] for k, v in json.load(_f)["palettes"].items() if v["num_colours_enum"] == 5}

@functools.lru_cache(maxsize=None)
def part_names(ship):
    path = ROOT / "nms_procgen" / "names" / f"{ship}.json"
    names = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            for row in json.load(f):
                names.setdefault(row["id"].upper(), row["name"])
    return names


def humanize(part_id):
    """Tidy a raw descriptor id into a readable label: _SUBWINGS_A3 -> 'Subwings A3',
    _WINGS_NONE -> 'Wings (none)'. The curated names in names/<ship>.json override this."""
    tokens = part_id.strip("_").split("_")
    if not tokens or not tokens[0]:
        return part_id
    group, rest = tokens[0].title(), "_".join(tokens[1:])
    if not rest:
        return group
    up = rest.upper()
    if up.startswith(("NULL", "NONE")):
        return f"{group} (none)"
    flag = ""
    if up.endswith("XNEVER"):
        rest, flag = rest[:-6], " (unused)"
    elif up.endswith("XRARE"):
        rest, flag = rest[:-5], " (rare)"
    return f"{group} {rest.title()}{flag}".strip()


def part_label(names, part_id):
    """Curated name if we have one, otherwise a tidied version of the raw id."""
    return names.get(part_id) or humanize(part_id)


def group_label(names, group_type):
    """What a group of parts is, as a person would say it.

    The game's own word for a group is an abbreviation with the shape of a filename -- _LSIDEACC_,
    _B33FACC_, _TS5A_ -- which is no use in a list to choose from. names/<kind>.json carries a
    plain name for each one; anything not in there is tidied the way a part id is.
    """
    return names.get(group_type.upper()) or humanize(group_type) or group_type


def option_label(names, group_type, part_id):
    """What one choice within a group is: its own name if it has one, else the group's and its
    number. "_TS5A_7" in a group called Stock plate reads "Stock plate 7" rather than "Ts5A 7"."""
    if names.get(part_id):
        return names[part_id]
    head = group_type.upper().rstrip("_")
    up = part_id.upper()
    if not head or not up.startswith(head + "_"):
        return humanize(part_id)
    rest, flag = up[len(head) + 1:], ""
    if rest.endswith("XRARE"):
        rest, flag = rest[:-5], " (rare)"
    elif rest.endswith("XNEVER"):
        rest, flag = rest[:-6], " (unused)"
    base = group_label(names, group_type)
    if rest.startswith(("NULL", "NONE", "EMPTY")):
        return f"No {base[0].lower() + base[1:]}{flag}"
    return f"{base} {rest.title()}{flag}".strip()


#  The standard tool's description begins by choosing between the ordinary shape and three rare
#  ones, and the game has a word for each of those three: Experimental is what it calls a
#  "pristine" tool (BASESTATS_PRISTINE_L) and Alien is BASESTATS_ALIEN_L. The third is the tool
#  you start the game with. Which of the four a seed grows is read straight off the generator,
#  so it is the game's own choice rather than a guess from the shape.
TOOL_VARIANTS = {"_MULTITOOL_STARTXRARE": "Starter", "_MULTITOOL_PRISTINEXRARE": "Experimental",
                 "_MULTITOOL_ALIENXRARE": "Alien"}


def tool_variant(kind, seed):
    """"Experimental", "Alien", "Starter" or None for a standard tool, from its seed."""
    if kind != "multitool" or not seed:
        return None
    try:
        from nms_procgen.generator import generate
        for _, pid in generate(int(str(seed), 0), kind):
            if pid in TOOL_VARIANTS:
                return TOOL_VARIANTS[pid]
    except Exception:       # a tool with no readable seed is still a tool
        return None
    return None


#  Pistol or rifle. The game has both as named types of its own, and the difference is plainly
#  the length -- a pistol is a one-handed tool, a rifle a long one -- but its description of the
#  standard tool never says which it is building, so there is nothing to read out. It is measured
#  off the model instead, which is the same thing a player does by looking at it.
#
#  Where to draw the line was measured rather than picked. Across 2,855 ordinary tools the
#  lengths fall in two heaps with a clear valley between them: the short ones run 0.48 to 1.11
#  and the long ones 1.20 to 1.61, and nothing at all lands in the 0.086 between. The barrel is
#  what decides it -- barrels 1, 3 and 5 are short, 2 and 4 are long, with no crossings in that
#  sample -- but the length is what is measured, so a barrel added in a later update sorts
#  itself by how long it makes the tool instead of needing a new list here.
#
#  This is ours, not the game's: the game stores its own flag on a tool it gave you (the save
#  calls it "large"), which the Multi-tools page shows separately, and if the two ever disagree
#  you can see both.
RIFLE_LENGTH = 1.15


@functools.lru_cache(maxsize=4096)
def tool_shape(kind, seed):
    """"Pistol" or "Rifle" for an ordinary multi-tool, from how long the thing comes out.

    Only the standard tool: the rare three are types in their own right and the game names them,
    and a staff is a staff however long it is -- at nearly four units it would otherwise be the
    longest rifle in the game.
    """
    if kind != "multitool" or not seed:
        return None
    try:
        from nms_procgen import model3d
        lo, hi = model3d.ship_model(int(str(seed), 0), kind)["bounds"]
    except Exception:       # no game files, or a seed that will not parse: say nothing
        return None
    return "Rifle" if hi[2] - lo[2] >= RIFLE_LENGTH else "Pistol"


def tool_type_name(filename, seed=None):
    """What kind of multi-tool a save's model file is, in the game's words where it has them."""
    kind = ship_alias(filename)
    if kind not in TOOL_LABELS:
        return os.path.basename(filename or "").split(".")[0].title() or "Multi-tool"
    label = TOOL_LABELS[kind]
    word = tool_variant(kind, seed) or tool_shape(kind, seed)
    return f"{word} {label}" if word else label


def ship_alias(filename):
    base = os.path.basename(filename or "").lower().replace(".scene.mbin", ".descriptor.mbin")
    return next((alias for alias, rel in ROOTS.items() if rel.split("/")[-1] == base), None)


class GameRunning(RuntimeError):
    pass


def _running_by_snapshot(exe):
    """Is `exe` running, asked of Windows directly rather than by starting a program to ask.

    Walking the process list costs about a millisecond. Shelling out to tasklist costs two
    hundred, and the page asks every few seconds, so that was a fifth of a second of the
    machine's attention spent, over and over, on a question with a one-word answer.
    """
    import ctypes
    from ctypes import wintypes

    class ENTRY(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260)]

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)       # TH32CS_SNAPPROCESS
    if snap == -1:
        raise OSError("no process snapshot")
    try:
        e = ENTRY()
        e.dwSize = ctypes.sizeof(ENTRY)
        found = k32.Process32First(snap, ctypes.byref(e))
        want = exe.lower().encode()
        while found:
            if e.szExeFile.lower() == want:
                return True
            found = k32.Process32Next(snap, ctypes.byref(e))
        return False
    finally:
        k32.CloseHandle(snap)


_RUNNING = [0.0, False]   # when it was last asked, and what the answer was


def game_running(fresh: bool = False):
    """Whether No Man's Sky is up. `fresh` skips the moment's grace before a write."""
    now = time.monotonic()
    if not fresh and now - _RUNNING[0] < 1.5:
        return _RUNNING[1]
    try:
        answer = _running_by_snapshot("NMS.exe")
    except Exception:   # not Windows, or the call was refused: fall back to asking the shell
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq NMS.exe"], capture_output=True,
                                 text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            answer = "NMS.exe" in out
        except OSError:
            answer = False
    _RUNNING[0], _RUNNING[1] = now, answer
    return answer


def open_save(path):
    from nms_save import wgs
    if not path or (not wgs.is_handle(path) and not os.path.exists(path)):
        raise ValueError("Missing or invalid save path")
    return save.open_save(path)


def write(opened):
    # Asked afresh: the answer the page is showing may be a second or two old, and a second or
    # two is long enough to start the game in.
    if game_running(fresh=True):
        raise GameRunning("No Man's Sky is running -- quit the game first, or it will overwrite this change.")
    return opened.write()


def body():
    return request.get_json(force=True) or {}


def limit_seconds(b, default=120):
    """Seconds a search may run; None (or 0) means "keep going until I press Stop"."""
    v = b.get("seconds", default)
    if v in (None, 0, "", "0"):
        return None
    return max(5.0, min(float(v), 86400.0))


GAME_DATA_ERRORS = (gameversion.GameDataError, gamefiles.GameFileError, gamepath.GamePathError,
                    items.ItemError, quests.QuestDataError)


UPDATE_HINT = ("No Man's Sky looks different than expected -- it was probably updated. "
               "Open Save > Game data and press 'Re-read game files'. If that does not help, this part of "
               "the tool needs updating for the new game version.")


def model_filename(ship):
    if ship in SPECIAL_SHIPS:
        return SPECIAL_SHIPS[ship]["entry"]["Resource"]["Filename"]
    if ship not in SHIP_MODELS:
        raise ValueError(f"unknown ship type {ship!r}")
    return SHIP_MODELS[ship]


NO_SEED_LOOK = set()  # every scannable type's colour comes from its seed (sentinels included)


def parse_look(raw):
    look = {}
    for k in ("primary", "secondary", "body", "undercoat"):
        v = [int(x) for x in (raw or {}).get(k) or []]
        if any(not 0 <= x < 64 for x in v):
            raise ValueError(f"{k} colour index must be 0-63")
        if v:
            look[k] = set(v)
    modes = [str(m).upper() for m in (raw or {}).get("mode") or []]
    if set(modes) - set(textures.mode_names()):
        raise ValueError(f"unknown hull finish; choose from {', '.join(textures.mode_names())}")
    if modes:
        look["mode"] = set(modes)
    return look

JOBS: dict[str, dict] = {}
