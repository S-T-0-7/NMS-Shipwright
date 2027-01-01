"""Add the class layouts the tool reads to nms_save/layouts.json, from the installed game.

    python scripts/extend_layouts.py dry     # show what would be added
    python scripts/extend_layouts.py write   # add it

Run it after a game update, or after adding a feature that reads a new game class, while NMS.exe
and the archives can be read (set NMS_DIR first if the install is not the default one). The script
runs the reading code against the exe with an empty cache and records every class and element link
it reaches. Classes and links already in the table are left alone. A class with two layouts, a link
with two children, or a stored GUID that no longer matches the exe stops the run before anything is
written.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLE = os.path.join(REPO, "nms_save", "layouts.json")


def main(mode: str) -> int:
    os.environ["NMS_TOOL_CACHE"] = tempfile.mkdtemp(prefix="extend_layouts_")  # nothing from the app's cache
    sys.path.insert(0, REPO)
    from nms_save import extras, gamemeta, items, quests
    from nms_procgen import corvette_parts

    seen, links = {}, {}  # (class name, GUID) -> layout; (parent, field) -> set of child names
    real_layout, real_element = gamemeta.ExeMeta.layout, gamemeta.ExeMeta.element

    def layout(self, name):
        lay = real_layout(self, name)
        seen.setdefault((lay.name, lay.guid), lay)
        return lay

    def element(self, lay, field):
        child = real_element(self, lay, field)
        seen.setdefault((child.name, child.guid), child)
        links.setdefault((lay.name, field), set()).add(child.name)
        return child

    gamemeta.ExeMeta.layout, gamemeta.ExeMeta.element = layout, element
    try:
        items.inventory_caps()
        items.stat_ranges()
        items.read_game_catalogue()
        corvette_parts.parts()
        corvette_parts.catalogue()
        extras.shop_specials()
        extras.recipes()
    finally:
        gamemeta.ExeMeta.layout, gamemeta.ExeMeta.element = real_layout, real_element

    with open(TABLE, encoding="utf-8") as f:
        table = json.load(f)
    have = {c["name"]: c for c in table["classes"]}
    have_links = {(l["parent"], l["field"]): l["child"] for l in table["element_links"]}
    problems = []

    guids = {}
    for (name, guid), _lay in seen.items():
        guids.setdefault(name, set()).add(guid)
    for name, gs in sorted(guids.items()):
        if len(gs) > 1:
            problems.append(f"{name} has {len(gs)} layouts in the exe")
        if name in have and int(have[name]["layout_guid"], 16) not in gs:
            problems.append(f"{name}: stored GUID {have[name]['layout_guid']} is not the exe's")

    new_classes = []
    for (name, _guid), lay in sorted(seen.items(), key=lambda kv: kv[0][0]):
        if name in have:
            continue
        new_classes.append({
            "name": name,
            "name_hash": f"0x{lay.name_hash & 0xFFFFFFFF:08X}",
            "layout_guid": f"0x{lay.guid:016X}",
            "size": lay.size,
            "fields_all": {f: {"offset": v["offset"], "size": v["size"], "count": v["count"], "type": v["type"]}
                           for f, v in lay.fields.items()},
        })

    new_links = []
    for (parent, field), children in sorted(links.items()):
        if len(children) > 1:
            problems.append(f"{parent}.{field} has {len(children)} children in the exe")
        child = next(iter(children))
        if (parent, field) in have_links:
            if have_links[(parent, field)] != child:
                problems.append(f"{parent}.{field}: stored child {have_links[(parent, field)]} is not {child}")
            continue
        new_links.append({"parent": parent, "field": field, "child": child})

    print("new classes:", len(new_classes), [c["name"] for c in new_classes])
    print("new element links:", len(new_links))
    for link in new_links:
        print("   ", link["parent"], ".", link["field"], "->", link["child"])
    for p in problems:
        print("PROBLEM:", p)
    if problems:
        print("stopped: problems above, nothing written")
        return 1
    if mode != "write":
        print("dry run: nothing written")
        return 0
    table["classes"] = sorted(table["classes"] + new_classes, key=lambda c: c["name"])
    table["element_links"] = sorted(table["element_links"] + new_links, key=lambda l: (l["parent"], l["field"]))
    with open(TABLE, "w", encoding="utf-8") as f:
        json.dump(table, f, indent=1)
        f.write("\n")
    print("written:", TABLE, len(table["classes"]), "classes,", len(table["element_links"]), "links")
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "dry"
    if mode not in ("dry", "write"):
        raise SystemExit(__doc__)
    raise SystemExit(main(mode))
