"""Every item the game knows (substances, products, technology), read from the game's tables,
and inventory editing on a readable save (the same edits NomNom makes).

Inventories are addressed by a path from PlayerStateData, e.g. "Inventory",
"ShipOwnership.3.Inventory_TechOnly", "Multitools.0.Store" (see list_inventories).
"""
from __future__ import annotations

import functools
import json
import os
import re
import struct

from . import gamefiles, gamemeta, gamepath, quests
from .gamefiles import array, cstr, i32, read, vstr

TABLES = {  # save InventoryType -> (table file, table class, row class)
    "Substance": ("nms_reality_gcsubstancetable.mbin", "cGcSubstanceTable", "cGcRealitySubstanceData"),
    "Product": ("nms_reality_gcproducttable.mbin", "cGcProductTable", "cGcProductData"),
    "Technology": ("nms_reality_gctechnologytable.mbin", "cGcTechnologyTable", "cGcTechnology"),
}
EXTRA_PRODUCTS = {  # more product tables, tagged so they can be unlocked as a group
    "base": "nms_basepartproducts.mbin",            # base building parts
    "customisation": "nms_modularcustomisationproducts.mbin",  # ship / vehicle customisation parts
}
STACK_BASE = {"Substance": 9999, "Product": 10}  # the game rescales MaxAmount for the inventory's stack group
_MARKUP = re.compile(r"<[^>]*>")
PS = ("BaseContext", "PlayerStateData")


class ItemError(ValueError):
    pass


class InventoryError(ValueError):
    """A slot edit the game does not allow, or a bad request. That is the user's mistake, not a
    problem with the game's data, so the page answers it with a 400 instead of a 503."""
    pass


def _english(loc_id: str) -> str:
    return _MARKUP.sub("", quests.strings().get(loc_id, "")).strip()


@functools.lru_cache(maxsize=1)
def catalogue() -> dict:
    """{id: {"id", "type", "name", "stack", "charge", "chargeable", "upgrade", "group"}} for every item.

    Read from the game's own tables while its archives can be read. When they are locked (a Game
    Pass copy), the copy shipped with the tool stands in: the same names, types and stack sizes.
    The pictures have their own shipped copy (see icons.py).
    """
    try:
        return read_game_catalogue()
    except gamepath.GamePathError:
        shipped = shipped_table()
        if shipped is None:
            raise
        return shipped["items"]


def read_game_catalogue() -> dict:
    """The same table read from the game's files. Slow, so catalogue() keeps the result."""
    meta = gamemeta.exe_meta()
    folder = gamefiles.extract(os.path.join(gamefiles.CACHE, "tables"),
                               [f"metadata/reality/tables/{t[0]}*" for t in TABLES.values()]
                               + [f"metadata/reality/tables/{f}*" for f in EXTRA_PRODUCTS.values()],
                               "NMSARC.MetadataEtc.pak")
    out = {}
    sources = {v: k for k, v in EXTRA_PRODUCTS.items()}
    tables = [(k, *v) for k, v in TABLES.items()] + [("Product", f, "cGcProductTable", "cGcProductData")
                                                     for f in EXTRA_PRODUCTS.values()]
    for kind, fname, table_cls, row_cls in tables:
        path = os.path.join(folder, fname)
        if not os.path.exists(path):
            continue
        b, table, row = read(path), meta.layout(table_cls), meta.layout(row_cls)
        base, n = array(b, 0x20 + table.off("Table"))
        f = row.fields
        for k in range(n):
            o = base + k * row.size
            iid = cstr(b, o + f["ID"]["offset"], f["ID"]["size"])
            if not iid:
                continue
            name = (_english(cstr(b, o + f["Name"]["offset"], f["Name"]["size"]))
                    or _english(cstr(b, o + f["NameLower"]["offset"], f["NameLower"]["size"]))
                    or iid.replace("_", " ").title())
            it = {"id": iid, "type": kind, "name": name.title() if name.isupper() else name,
                  #  The texture the game draws this item with, so a page can show the same
                  #  picture the inventory screen does. Every row names one.
                  "icon": vstr(b, o + f["Icon"]["offset"]) if "Icon" in f else ""}
            if kind == "Technology":
                it.update(charge=i32(b, o + f["ChargeAmount"]["offset"]),
                          chargeable=bool(b[o + f["Chargeable"]["offset"]]),
                          upgrade=bool(b[o + f["Upgrade"]["offset"]]), core=bool(b[o + f["Core"]["offset"]]),
                          group=_english(cstr(b, o + f["Group"]["offset"], f["Group"]["size"])))
            else:
                it["stack"] = max(1, STACK_BASE[kind] * i32(b, o + f["StackMultiplier"]["offset"]))
                if kind == "Product":
                    it["craftable"] = bool(b[o + f["IsCraftable"]["offset"]])
                if kind == "Substance":
                    it["stack"] = STACK_BASE[kind]
            it["source"] = sources.get(fname, "main")
            out.setdefault(iid, it)
    if not out:
        raise ItemError("item tables not found in the game files")
    return out


TABLE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "items_table.json")


@functools.lru_cache(maxsize=1)
def shipped_table() -> dict | None:
    """The copy of the item tables shipped with the tool (items_table.json), or None if it is missing."""
    try:
        with open(TABLE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("items"), dict) else None


def exe_stamp() -> dict:
    """Which build the exe is, recorded the way layouts.json records it: the PE date and the size in bytes."""
    path = gamefiles.readable_exe()
    with open(path, "rb") as f:
        f.seek(0x3C)                        # where the PE header starts
        pe = struct.unpack("<I", f.read(4))[0]
        f.seek(pe + 8)                      # TimeDateStamp, after "PE\0\0" and the machine and section count
        stamp = struct.unpack("<I", f.read(4))[0]
    return {"timestamp": stamp, "bytes": os.path.getsize(path)}


def write_shipped_table(path: str = TABLE_FILE) -> int:
    """Rebuild the shipped copy from the installed game. Run it after every game update, while the
    archives can be read:  python -c "from nms_save import items; items.write_shipped_table()"
    Returns how many items were written.
    """
    cat = read_game_catalogue()
    rows = [json.dumps(k) + ": " + json.dumps(cat[k], sort_keys=True) for k in sorted(cat)]
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{\n"exe_build": ' + json.dumps(exe_stamp()) + ',\n"items": {\n')
        f.write(",\n".join(rows))
        f.write("\n}\n}\n")
    os.replace(tmp, path)
    shipped_table.cache_clear()
    return len(cat)


def item(iid: str) -> dict:
    """Catalogue entry for a save id ("^FUEL1" or "FUEL1"; procedural ids like "^UP_LAS3#12345" too).

    Falls back to the raw id if the game's tables cannot be read, so inventories stay editable
    even when a game update breaks the catalogue.
    """
    key = iid.lstrip("^").split("#")[0]
    try:
        known = catalogue().get(key)
    except Exception:
        known = None
    return known or {"id": key, "type": "", "name": key.replace("_", " ").title()}


# ------------------------------------------------------------ inventories --

def _ps(readable):
    d = readable
    for k in PS:
        d = d[k]
    return d


def _resolve(readable, path: str) -> dict:
    d = _ps(readable)
    for part in path.split("."):
        d = d[int(part)] if isinstance(d, list) else d[part]
    if not isinstance(d, dict) or "Slots" not in d:
        raise InventoryError(f"{path} is not an inventory")
    return d


FRIENDLY = {"Inventory": "Exosuit", "Inventory_TechOnly": "Exosuit technology", "Inventory_Cargo": "Exosuit cargo",
            "FreighterInventory": "Freighter", "FreighterInventory_TechOnly": "Freighter technology",
            "FreighterInventory_Cargo": "Freighter cargo", "ChestMagicInventory": "Base salvage capsule",
            "ChestMagic2Inventory": "Base salvage capsule 2", "CookingIngredientsInventory": "Nutrient processor",
            "CorvetteStorageInventory": "Corvette storage", "FishPlatformInventory": "Fishing rig",
            "FishBaitBoxInventory": "Bait box", "FoodUnitInventory": "Food unit"}
PART = {"Inventory": "", "Inventory_TechOnly": " technology", "Inventory_Cargo": " cargo", "Store": ""}


def list_inventories(readable) -> list[dict]:
    """Every editable inventory with a friendly name: [{path, name, group, used, slots, width, height}]."""
    ps, out = _ps(readable), []

    def add(path, name, group, inv):
        if inv.get("Width", 0) and inv.get("Height", 0) or inv.get("Slots"):
            out.append({"path": path, "name": name, "group": group, "used": len(inv.get("Slots", [])),
                        "slots": len(inv.get("ValidSlotIndices", [])), "width": inv.get("Width", 0),
                        "height": inv.get("Height", 0), "class": inv.get("Class", {}).get("InventoryClass", "")})
    for key in ("Inventory", "Inventory_TechOnly", "Inventory_Cargo"):
        if key in ps:
            add(key, FRIENDLY[key], "Exosuit", ps[key])
    for i, s in enumerate(ps.get("ShipOwnership", [])):
        if not s.get("Resource", {}).get("Filename"):
            continue
        label = s.get("Name") or f"Ship {i}"
        for key in ("Inventory", "Inventory_TechOnly", "Inventory_Cargo"):
            if key in s:
                add(f"ShipOwnership.{i}.{key}", label + PART[key], "Starships", s[key])
    for key in ("FreighterInventory", "FreighterInventory_TechOnly", "FreighterInventory_Cargo"):
        if key in ps:
            add(key, FRIENDLY[key], "Freighter", ps[key])
    for i, m in enumerate(ps.get("Multitools", [])):
        if m.get("Resource", {}).get("Filename") or m.get("Store", {}).get("Slots"):
            add(f"Multitools.{i}.Store", m.get("Name") or f"Multi-tool {i + 1}", "Multi-tools", m["Store"])
    for i, v in enumerate(ps.get("VehicleOwnership", [])):
        if not v.get("Resource", {}).get("Filename"):
            continue
        label = v.get("Name") or VEHICLES.get(i, f"Exocraft {i}")
        for key in ("Inventory", "Inventory_TechOnly"):
            if key in v:
                add(f"VehicleOwnership.{i}.{key}", label + PART[key], "Exocraft", v[key])
    for n in range(1, 11):
        key = f"Chest{n}Inventory"
        if key in ps:
            add(key, f"Storage container {n - 1}", "Base storage", ps[key])
    for key in ("ChestMagicInventory", "ChestMagic2Inventory", "CookingIngredientsInventory", "CorvetteStorageInventory",
                "FishPlatformInventory", "FishBaitBoxInventory", "FoodUnitInventory"):
        if key in ps:
            add(key, FRIENDLY[key], "Base storage", ps[key])
    return [x for x in out if x["slots"] or x["used"]]


VEHICLES = {0: "Roamer", 1: "Nomad", 2: "Colossus", 3: "Pilgrim", 4: "Nautilon", 5: "Minotaur", 6: "Nautilon (unused)"}


SLOT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slot_limits.json")
PLAYER_INVENTORIES = ("Inventory", "Inventory_TechOnly", "Inventory_Cargo")  # the Exosuit's three
BALANCE_FILES = (("normal", "defaultinventorybalance.mbin"),
                 ("survival", "defaultinventorybalancesurvival.mbin"))
# Errors that mean the game's files cannot be read here (as opposed to a table that changed).
LIMITS_UNREADABLE = (gamepath.GamePathError, gamefiles.GameFileError, gamemeta.MetaError, ItemError)


@functools.lru_cache(maxsize=1)
def inventory_caps() -> dict:
    """The slot limits the game allows, read from its own tables.

    {"ship": {row: {"general": (C, B, A, S), "tech": (...), "cargo": (...)}},
     "weapon": (C, B, A, S),
     "player": {"normal": {"general": n, "tech": n, "cargo": n}, "survival": {...}}}
    Ship rows are the game's ship-type numbers (see systemgen.CLASS_NAMES); 5 and 11 are unused.
    """
    m = gamemeta.exe_meta()
    folder = gamefiles.extract(os.path.join(gamefiles.CACHE, "invtable"), ["*inventorytable*"], "NMSARC.GLOBALS.pak")
    b = read(os.path.join(folder, "inventorytable.mbin"))
    table = m.layout("cGcInventoryTable")
    if not table.matches(b):
        raise ItemError("the game's inventory table is not the layout this version expects")
    row = m.element(table, "ShipInventoryMaxUpgradeSize")
    base = 0x20 + table.off("ShipInventoryMaxUpgradeSize")
    ships = {}
    for i in range(12):
        q = base + i * row.size
        got = {name: struct.unpack_from("<4i", b, q + row.fields[field]["offset"])
               for name, field in (("general", "MaxInventoryCapacity"), ("tech", "MaxTechInventoryCapacity"),
                                   ("cargo", "MaxCargoInventoryCapacity"))}
        if any(got["general"]):
            ships[i] = got
    weapon = struct.unpack_from("<4i", b, 0x20 + table.off("WeaponInventoryMaxUpgradeSize"))
    return {"ship": ships, "weapon": weapon, "player": _player_caps(m)}


def _player_caps(m) -> dict:
    """The Exosuit's limits. Its general and technology grids are the personal sizes in the game's
    inventory balance (cGcInventoryStoreBalance). The game gives cargo no slots anywhere (every ship
    row and every layout entry is 0), so the Exosuit's cargo limit is 0 as well."""
    store = m.layout("cGcInventoryStoreBalance")
    folder = gamefiles.extract(os.path.join(gamefiles.CACHE, "balance"), ["*defaultinventorybalance*"],
                               "NMSARC.MetadataEtc.pak")
    out = {}
    for variant, name in BALANCE_FILES:
        b = read(os.path.join(folder, name))
        gamemeta.check(store, b, name)
        size = {f: struct.unpack_from("<i", b, 0x20 + store.off(f))[0] for f in
                ("PlayerPersonalInventoryCargoHeight", "PlayerPersonalInventoryCargoWidth",
                 "PlayerPersonalInventoryTechHeight", "PlayerPersonalInventoryTechWidth")}
        out[variant] = {"general": size["PlayerPersonalInventoryCargoHeight"] * size["PlayerPersonalInventoryCargoWidth"],
                        "tech": size["PlayerPersonalInventoryTechHeight"] * size["PlayerPersonalInventoryTechWidth"],
                        "cargo": 0}
    return out


@functools.lru_cache(maxsize=1)
def shipped_limits() -> dict | None:
    """The copy of inventory_caps() shipped with the tool (slot_limits.json), or None if it is missing."""
    try:
        with open(SLOT_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return {"ship": {int(k): {kind: tuple(v) for kind, v in rows.items()} for k, rows in data["ship"].items()},
                "weapon": tuple(data["weapon"]),
                "player": data["player"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def slot_limits() -> dict:
    """inventory_caps() while the game's files can be read, otherwise the copy shipped with the tool.

    A table that changed in a game update is still reported: the shipped copy was made from another
    build, so it must not stand in for a table that no longer matches.
    """
    try:
        return inventory_caps()
    except gamemeta.LayoutMismatch:
        raise
    except (gamepath.GamePathError, gamemeta.MetaError):
        shipped = shipped_limits()
        if shipped is None:
            raise
        return shipped


def write_shipped_limits(path: str = SLOT_FILE) -> dict:
    """Rebuild the shipped slot limits from the installed game. Run it after every game update, while
    the archives can be read:  python -c "from nms_save import items; items.write_shipped_limits()"
    """
    caps = inventory_caps()
    data = {"exe_build": exe_stamp(),
            "ship": {str(k): {kind: list(v) for kind, v in rows.items()} for k, rows in sorted(caps["ship"].items())},
            "weapon": list(caps["weapon"]),
            "player": caps["player"]}
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    shipped_limits.cache_clear()
    return data


@functools.lru_cache(maxsize=1)
def stat_ranges() -> dict:
    """Stat ranges the game rolls within, from its own table.

    {"ships": {type row: {class 0-3: [{"id", "name", "min", "max"}]}}}, names from the game's text.
    """
    import struct
    folder = gamefiles.extract(os.path.join(gamefiles.CACHE, "invtable"), ["*inventorytable*"], "NMSARC.GLOBALS.pak")
    b = read(os.path.join(folder, "inventorytable.mbin"))
    m = gamemeta.exe_meta()
    table = m.layout("cGcInventoryTable")
    if not table.matches(b):
        raise ItemError("the game's inventory table is not the layout this version expects")
    # The game's table points agility at the hyperdrive text, so that one gets a name here.
    names = {"SHIP_AGILE": "Manoeuvrability"}
    stat = m.element(table, "BaseStats")
    base, n = array(b, 0x20 + table.off("BaseStats"))
    for k in range(n):
        o = base + k * stat.size
        names.setdefault(cstr(b, o, 16), _english(cstr(b, o + stat.off("LocID"), 16)))
    per_ship = m.element(table, "ShipBaseStatsData")
    per_class = m.element(per_ship, "BaseStatsPerClass")
    entry = m.element(per_class, "BaseStats")
    start = 0x20 + table.off("ShipBaseStatsData")
    ships = {}
    for row in range(12):
        classes = {}
        for cls in range(4):
            at, count = array(b, start + row * per_ship.size + cls * per_class.size)
            rows = []
            for k in range(count):
                o = at + k * entry.size
                sid = cstr(b, o, 16)
                mx, _mxa, mn, _mna = struct.unpack_from("<ffff", b, o + entry.off("Max"))
                if sid and mx and sid != "ROBOT_SHIP":  # that one is a marker, not a stat
                    rows.append({"id": sid, "name": names.get(sid) or sid.replace("_", " ").title(),
                                 "min": round(mn, 2), "max": round(mx, 2)})
            if rows:
                classes[cls] = rows
        if classes:
            ships[row] = classes
    return {"ships": ships}


CLASS_ORDER = ("C", "B", "A", "S")
SHIP_ROWS = {"INDUSTRIAL": 0, "DROPSHIPS": 1, "FIGHTERS": 2, "SCIENTIFIC": 3, "SHUTTLE": 4, "S-CLASS": 6,
             "BIOPARTS": 7, "SAILSHIP": 8, "SENTINELSHIP": 9, "CORVETTE": 10}


def _ship_row(filename: str) -> int | None:
    parts = (filename or "").upper().split("/")
    return next((SHIP_ROWS[p] for p in parts if p in SHIP_ROWS), None)


def max_slots(readable, path: str, inv: dict) -> int | None:
    """The most slots the game allows in this inventory (0 means none at all). None means the game's
    tables do not cover this kind of inventory (base storage, for one). Raises if the limits cannot
    be read, so an edit is never made against a guessed limit."""
    name = (inv.get("Class", {}) or {}).get("InventoryClass") or "C"
    cls = CLASS_ORDER.index(name) if name in CLASS_ORDER else 0
    caps = slot_limits()
    kind = "cargo" if path.endswith("_Cargo") else "tech" if path.endswith("_TechOnly") else "general"
    if path.startswith("Multitools"):
        return caps["weapon"][cls] if kind == "general" else None
    if path in PLAYER_INVENTORIES:
        return caps["player"][_personal_variant(readable)][kind]
    if path.startswith("ShipOwnership"):
        entry = _resolve_parent(readable, path)
        row = _ship_row((entry.get("Resource", {}) or {}).get("Filename", ""))
    elif path.startswith("FreighterInventory"):
        row = 0
    else:
        return None
    per = caps["ship"].get(row, {}).get(kind) if row is not None else None
    return per[cls] if per else None


def _personal_variant(readable) -> str:
    """Survival saves use the survival balance for the Exosuit; every other preset uses the normal one."""
    preset = (_ps(readable).get("DifficultyState") or {}).get("Preset") or {}
    return "survival" if preset.get("DifficultyPresetType") == "Survival" else "normal"


def _cap_for_display(readable, path: str, inv: dict) -> int | None:
    """The limit to show next to an inventory. None when the limits cannot be read; edits still refuse."""
    try:
        return max_slots(readable, path, inv)
    except LIMITS_UNREADABLE:
        return None


def _resolve_parent(readable, path: str) -> dict:
    d = _ps(readable)
    for part in path.split(".")[:-1]:
        d = d[int(part)] if isinstance(d, list) else d[part]
    return d if isinstance(d, dict) else {}


def get_inventory(readable, path: str) -> dict:
    inv = _resolve(readable, path)
    valid = {(v["X"], v["Y"]) for v in inv.get("ValidSlotIndices", [])}
    slots = []
    for s in inv.get("Slots", []):
        it = item(s["Id"])
        slots.append({"x": s["Index"]["X"], "y": s["Index"]["Y"], "id": s["Id"], "name": it["name"],
                      "type": s["Type"]["InventoryType"], "amount": s["Amount"], "max": s["MaxAmount"],
                      "damaged": s.get("DamageFactor", 0) > 0 or not s.get("FullyInstalled", True)})
    return {"path": path, "width": inv["Width"], "height": inv["Height"], "valid": sorted(valid),
            "class": inv.get("Class", {}).get("InventoryClass", ""), "slots": slots,
            "max_slots": _cap_for_display(readable, path, inv)}


def _grid(inv) -> list:
    """Every cell of the grid, row by row, growing it to the usual 10 wide if it is unset."""
    w, h = inv.get("Width") or 10, inv.get("Height") or 1
    return [(i, j) for j in range(h) for i in range(w)]


def _grow_grid(inv, x, y):
    inv["Width"] = max(inv.get("Width") or 0, x + 1)
    inv["Height"] = max(inv.get("Height") or 0, y + 1)


def _set_slot_count(inv, want: int, cap: int | None):
    """Add or remove slots so the inventory has `want` of them, never more than the game allows.
    A limit of 0 is a real limit (no slots at all), so only None means there is no limit."""
    if want < 0 or (want == 0 and cap != 0):
        raise InventoryError("an inventory needs at least one slot")
    if cap is not None and want > cap:
        raise InventoryError(f"the game allows at most {cap} slots here")
    width = inv.get("Width") or 10
    height = max(inv.get("Height") or 1, -(-want // width))
    order = [(i, j) for j in range(height) for i in range(width)]
    keep = order[:want]
    holding = {(s["Index"]["X"], s["Index"]["Y"]) for s in inv["Slots"]}
    lost = holding - set(keep)
    if lost:
        raise InventoryError(f"{len(lost)} slot(s) being removed still hold items -- empty them first")
    inv["Width"], inv["Height"] = width, height
    inv["ValidSlotIndices"] = [{"X": i, "Y": j} for i, j in keep]


def _expand(inv, cap: int | None):
    """Unlock slots in grid order until the inventory has `cap` of them. Slots already open stay open.
    With no known limit (cap None) every cell of the grid is unlocked."""
    width = inv.get("Width") or 10
    want = len(_grid(inv)) if cap is None else cap
    height = max(inv.get("Height") or 1, -(-want // width))
    chosen = {(v["X"], v["Y"]) for v in inv["ValidSlotIndices"]}
    for j in range(height):
        for i in range(width):
            if len(chosen) >= want:
                break
            chosen.add((i, j))
    inv["Width"], inv["Height"] = width, height
    inv["ValidSlotIndices"] = [{"X": x, "Y": y} for x, y in sorted(chosen, key=lambda c: (c[1], c[0]))]


def _slot_at(inv, x, y):
    return next((s for s in inv["Slots"] if s["Index"]["X"] == x and s["Index"]["Y"] == y), None)


def _new_slot(iid: str, x: int, y: int, amount=None) -> dict:
    it = item(iid)
    kind = it["type"]
    if not kind:
        catalogue()  # raises the real reason if the game tables are unreadable
        raise InventoryError(f"unknown item {iid!r}")
    if kind == "Technology":
        mx = it.get("charge") or 1
        amt = mx  # built fully charged
    else:
        mx = it["stack"]
        amt = mx if amount is None else max(1, min(int(amount), mx))
    return {"Type": {"InventoryType": kind}, "Id": "^" + it["id"], "Amount": amt, "MaxAmount": mx,
            "DamageFactor": 0.0, "FullyInstalled": True, "AddedAutomatically": False, "Index": {"X": x, "Y": y}}


def edit_inventory(readable, path: str, op: str, **kw) -> dict:
    """Apply one edit; returns the inventory. ops:
    set (x, y, id, amount?)  put an item in a slot (replaces what is there)
    amount (x, y, amount)    change a stack size
    remove (x, y)            empty a slot
    fill                     every stack to its maximum
    recharge                 every technology to full charge
    repair                   fix every damaged slot
    expand                   unlock every slot the game allows
    slots (count)            have exactly this many slots, adding or removing them
    unlock (x, y)            add one slot
    lock (x, y)              remove one slot (it must be empty)
    """
    inv = _resolve(readable, path)
    slots = inv["Slots"]
    x, y = kw.get("x"), kw.get("y")
    if op in ("set", "amount", "remove") and (x is None or y is None):
        raise InventoryError("slot coordinates missing")
    if op == "set":
        if not any(v["X"] == x and v["Y"] == y for v in inv["ValidSlotIndices"]):
            raise InventoryError("that slot is locked -- use 'Unlock all slots' first")
        old = _slot_at(inv, x, y)
        if old:
            slots.remove(old)
        slots.append(_new_slot(kw["id"], x, y, kw.get("amount")))
    elif op == "amount":
        s = _slot_at(inv, x, y)
        if not s:
            raise InventoryError("that slot is empty")
        s["Amount"] = max(0 if s["Type"]["InventoryType"] == "Technology" else 1, int(kw["amount"]))
        s["MaxAmount"] = max(s["MaxAmount"], s["Amount"])
    elif op == "remove":
        s = _slot_at(inv, x, y)
        if s:
            slots.remove(s)
    elif op == "fill":
        for s in slots:
            if s["Type"]["InventoryType"] != "Technology" and s["MaxAmount"] > 0:
                s["Amount"] = s["MaxAmount"]
    elif op == "recharge":
        for s in slots:
            if s["Type"]["InventoryType"] == "Technology" and s["MaxAmount"] > 0:
                s["Amount"] = s["MaxAmount"]
    elif op == "repair":
        for s in slots:
            s["DamageFactor"], s["FullyInstalled"] = 0.0, True
    elif op == "expand":
        _expand(inv, max_slots(readable, path, inv))
    elif op == "slots":
        _set_slot_count(inv, int(kw["count"]), max_slots(readable, path, inv))
    elif op in ("unlock", "lock"):
        valid = inv["ValidSlotIndices"]
        here = next((v for v in valid if (v["X"], v["Y"]) == (x, y)), None)
        if op == "unlock":
            cap = max_slots(readable, path, inv)
            if here:
                raise InventoryError("that slot is already there")
            if cap is not None and len(valid) >= cap:
                raise InventoryError(f"the game allows at most {cap} slots here")
            _grow_grid(inv, x, y)
            valid.append({"X": x, "Y": y})
        else:
            if not here:
                raise InventoryError("that slot is not there")
            if _slot_at(inv, x, y):
                raise InventoryError("take the item out of that slot first")
            valid.remove(here)
    else:
        raise InventoryError(f"unknown operation {op!r}")
    return get_inventory(readable, path)


def search_items(query: str, kind: str = "", limit: int = 60) -> list[dict]:
    q = query.strip().lower()
    rows = [it for it in catalogue().values() if (not kind or it["type"] == kind)
            and (not q or q in it["name"].lower() or q in it["id"].lower())]
    rows.sort(key=lambda it: (not it["name"].lower().startswith(q), it["name"]))
    return rows[:limit]
