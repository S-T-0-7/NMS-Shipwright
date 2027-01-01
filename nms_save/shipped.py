"""Copies of game tables, shipped with the tool for installs whose archives cannot be read.

A Game Pass copy keeps its archives locked, so the tables that come out of them (quest text, the
Quicksilver shop, the corvette build menu, the multi-tool choices) cannot be read there. The copy
in game_tables.json holds those tables as the installed game had them, made by write() while the
archives could be read. Each reader uses the game's own data whenever it can, and uses this copy
only when the archives are locked. Rebuild it after each game update, the same way as
items_table.json.
"""
import functools
import json
import os

from nms_save import gamepath

TABLE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_tables.json")

# The archives cannot be opened at all: they are locked, or there is no install. A broken read
# is not in this list on purpose: that is a problem to show, not a reason to use an old copy.
UNREADABLE = (gamepath.GamePathError,)


@functools.lru_cache(maxsize=1)
def _table():
    try:
        with open(TABLE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def section(name: str):
    """One table from the shipped copy, or None if the copy or that table is missing."""
    data = _table()
    return None if data is None else data.get(name)


def fall_back(name: str, live):
    """live() while the archives can be read; the shipped table `name` once they cannot."""
    try:
        return live()
    except UNREADABLE:
        copy = section(name)
        if copy is None:
            raise
        return copy


def _tool_facts(kind: str) -> dict:
    from nms_procgen import generator, textures
    painted = textures.seed_paints(kind)
    return {"choices": generator.choices_in(kind), "painted": painted,
            "alts": sorted(textures.paint_alts_for(kind)) if painted else []}


def write(path: str = TABLE_FILE) -> dict:
    """Rebuild the shipped copy from the installed game. Run it after every game update, while the
    archives can be read:  python -c "from nms_save import shipped; print(shipped.write())"
    Returns how many entries each table holds.
    """
    from nms_procgen import corvette_parts, generator
    from nms_save import extras, items, quests

    missions = quests._read_missions()
    wanted = set()  # the localisation lines the quests name; the rest of the language file is not needed
    for info in missions.values():
        for key, count in info["text"].values():
            if key:
                wanted.add(key.replace("%d", "1") if count > 1 else key)
    strings = quests._read_strings()
    catalogue = corvette_parts._read_catalogue()
    data = {
        "exe_build": items.exe_stamp(),
        "shop": extras._read_shop_specials(),
        "recipes": extras._read_recipes(),
        "word_groups": extras._read_word_groups(),
        "quest_missions": missions,
        "quest_text": {k: strings[k] for k in sorted(wanted) if k in strings},
        "corvette_catalogue": catalogue,
        # style numbers are int keys in the game's data; JSON keys are text, so they travel as pairs
        "corvette_parts": {pid: [[style, path] for style, path in models.items()]
                           for pid, models in corvette_parts._read_parts().items()},
        "corvette_drawable": sorted(m for m in catalogue if corvette_parts._drawable_live(m)),
        "multitool_types": {kind: _tool_facts(kind) for kind in generator.TOOLS},
    }
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("{\n")
        f.write(",\n".join(json.dumps(name) + ": " + json.dumps(value, sort_keys=True, separators=(",", ":"))
                           for name, value in data.items()))
        f.write("\n}\n")
    os.replace(tmp, path)
    _table.cache_clear()
    return {name: len(value) for name, value in data.items() if name != "exe_build"}
