"""Game-update robustness: caches tied to the game build, extraction stamps, graceful failures.

    python tests/test_robustness.py
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest

import numpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        os.environ["NMS_TOOL_CACHE"] = self.dir
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen", "webapp"))]:
            del sys.modules[mod]
        from nms_save import gamefiles, gameversion
        self.gamefiles, self.gameversion = gamefiles, gameversion
        gamefiles.CACHE = self.dir
        gameversion.BUILD_FILE = os.path.join(self.dir, "build.json")

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("NMS_TOOL_CACHE", None)
        sys.modules.pop("hgpaktool", None)  # tests that fake it must not leave it behind


class BuildTracking(Base):
    def test_new_build_drops_caches_derived_from_the_old_one(self):
        gv = self.gameversion
        os.makedirs(os.path.join(self.dir, "models"))
        with open(os.path.join(self.dir, "models", "a.npz"), "wb") as f:
            f.write(b"x")
        gv.build_id = lambda: {"exe": [1, 1], "paks": 1}
        self.assertTrue(gv.check()["first_run"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "models", "a.npz")), "same build keeps the cache")

        gv.check.cache_clear()
        gv.build_id = lambda: {"exe": [2, 2], "paks": 1}
        state = gv.check()
        self.assertTrue(state["changed"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "models")), "a game update drops derived caches")

    def test_missing_game_is_reported_clearly(self):
        gv = self.gameversion
        gv.exe_path = lambda: os.path.join(self.dir, "nope", "NMS.exe")
        with self.assertRaises(gv.GameDataError) as err:
            gv.build_id()
        self.assertIn("Game data", str(err.exception))


class Extraction(Base):
    def _fake_pak(self):
        calls = []

        class FakePak:
            def __init__(self, path):
                self.path = path

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract(self, filters):
                calls.append(tuple(filters))
                for f in filters:
                    yield f.replace("*", ""), b"data"

        sys.modules["hgpaktool"] = type("m", (), {"HGPAKFile": FakePak})
        with open(os.path.join(self.dir, "NMSARC.Test.pak"), "wb") as f:
            f.write(b"pak")
        self.gamefiles.banks = lambda: self.dir
        return calls

    def test_two_callers_can_share_a_folder(self):
        calls = self._fake_pak()
        dest = os.path.join(self.dir, "tables")
        self.gamefiles.extract(dest, ["one.mbin*"], "NMSARC.Test.pak")
        self.gamefiles.extract(dest, ["two.mbin*"], "NMSARC.Test.pak")
        self.assertTrue(os.path.exists(os.path.join(dest, "one.mbin")), "the second caller kept the first one's file")
        self.assertTrue(os.path.exists(os.path.join(dest, "two.mbin")))
        self.gamefiles.extract(dest, ["one.mbin*"], "NMSARC.Test.pak")
        self.assertEqual(len(calls), 2, "an unchanged game is not read again")

    def test_a_deleted_copy_is_extracted_again_next_run(self):
        """Within one run the check is remembered; a restart repairs a cache someone deleted from."""
        calls = self._fake_pak()
        dest = os.path.join(self.dir, "tables")
        self.gamefiles.extract(dest, ["one.mbin*"], "NMSARC.Test.pak")
        os.remove(os.path.join(dest, "one.mbin"))
        self.gamefiles.extract(dest, ["one.mbin*"], "NMSARC.Test.pak")
        self.assertEqual(len(calls), 1, "repeat calls in one run do not re-check every file")
        self.gamefiles.forget()  # as if the app were restarted
        self.gamefiles.extract(dest, ["one.mbin*"], "NMSARC.Test.pak")
        self.assertEqual(len(calls), 2)
        self.assertTrue(os.path.exists(os.path.join(dest, "one.mbin")))

    def test_nothing_found_says_what_to_do(self):
        class Empty:
            def __init__(self, path):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract(self, filters):
                return iter(())

        self._fake_pak()
        sys.modules["hgpaktool"] = type("m", (), {"HGPAKFile": Empty})
        with self.assertRaises(self.gamefiles.GameFileError) as err:
            self.gamefiles.extract(os.path.join(self.dir, "t"), ["missing.mbin*"], "NMSARC.Test.pak")
        self.assertIn("Re-read game files", str(err.exception))


class GracefulFailure(Base):
    def test_unknown_item_falls_back_to_its_id(self):
        from nms_save import items
        it = items.item("^NOT_A_REAL_ITEM")
        self.assertEqual(it["id"], "NOT_A_REAL_ITEM")
        self.assertEqual(it["name"], "Not A Real Item")

    def test_item_names_survive_unreadable_game_tables(self):
        from nms_save import items
        items.catalogue.cache_clear()
        broken = lambda: (_ for _ in ()).throw(items.ItemError("tables unreadable"))
        items.catalogue, real = broken, items.catalogue
        try:
            self.assertEqual(items.item("^FUEL1")["name"], "Fuel1")
        finally:
            items.catalogue = real

    def test_unreadable_exe_names_the_cause(self):
        from nms_save import gamemeta
        path = os.path.join(self.dir, "NMS.exe")
        with open(path, "wb") as f:
            f.write(b"not a program")
        with self.assertRaises(gamemeta.MetaError) as err:
            gamemeta.ExeMeta(path)
        self.assertIn("could not be read", str(err.exception))

    def test_save_with_a_stray_non_utf8_byte_still_decodes(self):
        # a customer's save carried a byte that is not valid UTF-8; strict decode used to crash
        # with "'utf-8' codec can't decode byte 0x80". It must decode and round-trip instead.
        import json
        from nms_save import codec
        raw = b'{"a":"name ab\x80cd","n":5}\x00'
        text, chunked, nul = codec.decode(raw)
        self.assertEqual(json.loads(text)["n"], 5)
        reraw = codec.encode(json.dumps(json.loads(text), separators=(",", ":")), chunked, nul)
        self.assertEqual(json.loads(codec.decode(reraw)[0])["n"], 5)


class GamePatchDrift(unittest.TestCase):
    """A game patch recompiles a function. One changed byte must not take the tool down.

    A user on 7.14 reported "gen: 0 signature matches" from a build that resolves cleanly on a
    Steam install, so the exact-match-or-die search was the whole failure. It now falls back to
    the closest match, and still refuses when the closest one is not clearly the right one --
    a wrong address does not fail, it quietly runs the wrong code.
    """

    def setUp(self):
        from nms_save import gamepath
        try:
            self.exe = os.path.join(gamepath.require(), "Binaries", "NMS.exe")
        except Exception as e:
            self.skipTest(f"game files not available: {e}")
        from nms_procgen import exeaddr
        self.E = exeaddr
        self.img = exeaddr._Image(self.exe)
        self.whole = self.img.text

    def _damage(self, va, n):
        """Change the first n bytes of the function at va, as a patch would."""
        t = bytearray(self.whole)
        at = va - self.img.base - self.img.tva
        for i in range(n):
            t[at + i] ^= 0xFF
        self.img.text = bytes(t)

    def test_the_signatures_match_this_install_exactly(self):
        for name in ("gen", "info", "planet_sentinels", "skip_a", "skip_b", "palette_table"):
            va, drift = self.E._locate(self.img, name)
            self.assertIsNotNone(va, f"{name} did not resolve")
            self.assertEqual(drift, 0, f"{name} needed a loose match on an unpatched install")

    def test_a_few_changed_bytes_still_find_the_function(self):
        va, _ = self.E._locate(self.img, "gen")
        self.assertIsNotNone(va)
        self._damage(va, 3)
        again, drift = self.E._locate(self.img, "gen")
        self.assertEqual(again, va)
        self.assertEqual(drift, 3)

    def test_the_generator_is_found_by_its_call_site_when_its_own_code_changes(self):
        """The one locator that does not read the function it is looking for.

        Exactly 1 place in the exe calls the generator, and the call is a shape -- 2 leas of
        the ship's buffers, a lea of the stack slot, the call -- not a byte pattern, so a
        prologue recompiled past all recognition leaves it standing.
        """
        va, _ = self.E._locate(self.img, "gen")
        self._damage(va, 40)
        self.assertIsNone(self.E._locate(self.img, "gen")[0], "40 changed bytes should not match")
        self.assertEqual(self.E._gen_from_call_site(self.img), va)

    def test_a_rewritten_prologue_is_refused_rather_than_guessed(self):
        va, _ = self.E._locate(self.img, "gen")
        self._damage(va, 20)
        again, why = self.E._locate(self.img, "gen")
        self.assertIsNone(again)
        self.assertIn("no match", why)


class ShipModels(unittest.TestCase):
    """The viewer must never end up with an invisible ship."""

    def setUp(self):
        os.environ.pop("NMS_TOOL_CACHE", None)  # these need the real copies of the game files
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen", "webapp"))]:
            del sys.modules[mod]
        from nms_procgen import model3d
        self.m = model3d
        self.real = model3d._material_class
        try:
            model3d.ship_meshes(0xA547AB958C97E439, "fighter")
        except Exception as e:
            self.skipTest(f"game files not available: {e}")

    def tearDown(self):
        self.m._material_class = self.real

    def _classes(self):
        return {m[3] for m in self.m.ship_meshes(0xA547AB958C97E439, "fighter")}

    def test_unreadable_materials_still_draw_the_hull(self):
        self.m._material_class = lambda material: (None, "")
        self.assertTrue(self._classes() & {"paint", "metal", "secondary"})

    def test_materials_that_all_claim_to_be_invisible_are_not_trusted(self):
        for pretend in (58, 59, 70, 71):  # reflection plane, shadow-only, volume, volume
            self.m._material_class = lambda material, k=pretend: (k, "")
            drawn = {c for c in self._classes() if c not in ("glow", "glass", "decal")}
            self.assertTrue(drawn, f"class {pretend} hid the whole ship")

    def test_decals_and_masks_are_their_own_overlay_not_skipped(self):
        """The panel lines, insignia and numbers the game projects onto the hull used to be
        skipped; now each is a "decal" the viewer lays over the surface. The genuinely invisible
        helpers (reflection planes, shadow-only, volumes) and particle effects stay out."""
        for kind in (12, 14, 23):  # decal, mask, decal
            self.m._material_class = lambda material, k=kind: (k, "")
            self.assertEqual(self.m.mat_class("x"), "decal", f"class {kind} is not a decal")
        self.m._material_class = lambda material: (0, "TkMaterialDeferredDecal")
        self.assertEqual(self.m.mat_class("x"), "decal", "the decal shader is not a decal")
        self.m._material_class = lambda material: (0, "TkMaterialParticle")
        self.assertEqual(self.m.mat_class("x"), "skip", "a particle effect should be skipped")
        for kind in (58, 59, 70, 71):  # reflection plane, shadow-only, volume, volume
            self.m._material_class = lambda material, k=kind: (k, "")
            self.assertEqual(self.m.mat_class("x"), "skip", f"class {kind} should stay skipped")
        # and the name-only fallback tells a decal from an invisible helper the same way
        self.assertEqual(self.m.name_class(r"X\FOO_DECAL.MATERIAL.MBIN"), "decal")
        self.assertEqual(self.m.name_class(r"X\FOO_MASKMAT.MATERIAL.MBIN"), "decal")
        self.assertEqual(self.m.name_class(r"X\FOO_SHADOW.MATERIAL.MBIN"), "skip")
        self.assertEqual(self.m.name_class(r"X\FOO_DEPTHMASK.MATERIAL.MBIN"), "skip")

    def test_a_ship_with_decals_draws_them(self):
        """End to end on the real game files: a ship that carries decal materials comes out with
        a decal group, so the overlay actually reaches the viewer."""
        model = self.m.ship_model(0xDEADBEEF, "fighter")
        classes = {k[0] if isinstance(k, tuple) else k for k in model["groups"]}
        self.assertIn("decal", classes, "the fighter's decals never made it into the model")
        self.assertTrue(classes & {"paint", "metal", "secondary"}, "lost the hull")

    def test_index_buffers_stay_inside_their_mesh(self):
        """The "16 bit indices" flag lies on some ships; a wrong width draws a black mess."""
        for ship, parts, seed in (("sentinel", ["_PIT_A"], 0), ("sentinel", None, 0x1234567890ABCDEF),
                                  ("fighter", None, 0xA547AB958C97E439)):
            model = self.m.ship_model(seed, ship, parts)
            for cls, (pos, nrm, uv, idx) in model["groups"].items():
                self.assertTrue(len(idx) % 3 == 0, f"{ship} {cls} has a partial triangle")
                self.assertLess(int(idx.max()), len(pos), f"{ship} {cls} points outside its own vertices")

    def test_ships_come_with_the_games_own_normals(self):
        """Every vertex must arrive with a unit normal, or the shading falls back to flat faces.

        A game update that moves the normal out of the data stream shows up here first: the
        geometry still draws, but every vector comes back as zero.
        """
        for ship in ("fighter", "shuttle", "explorer", "freighter", "sentinel"):
            model = self.m.ship_model("0x1", ship)
            n = numpy.concatenate([g[1] for g in model["groups"].values()])
            length = numpy.linalg.norm(n, axis=1)
            self.assertEqual(len(n), sum(len(g[0]) for g in model["groups"].values()))
            self.assertGreater(float((numpy.abs(length - 1) < 0.01).mean()), 0.99,
                               f"{ship} lost the normals the game ships with")

    def test_normals_point_the_way_the_triangles_do(self):
        """The decode is octahedral and easy to get subtly wrong -- a swapped pair of components
        still gives unit vectors, pointing somewhere else entirely. Averaging the faces round each
        vertex is a rough check, but a wrong decode cannot pass it."""
        model = self.m.ship_model("0x1", "fighter")
        pos = numpy.concatenate([g[0] for g in model["groups"].values()])
        nrm = numpy.concatenate([g[1] for g in model["groups"].values()])
        base, faces = 0, numpy.zeros_like(pos)
        for p, _, _, idx in model["groups"].values():
            tri = (idx[:len(idx) // 3 * 3].reshape(-1, 3) + base).astype(numpy.int64)
            cross = numpy.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])
            for c in range(3):
                numpy.add.at(faces, tri[:, c], cross)
            base += len(p)
        length = numpy.linalg.norm(faces, axis=1, keepdims=True)
        ok = length[:, 0] > 1e-9
        agree = (faces[ok] / length[ok] * nrm[ok]).sum(1)
        self.assertGreater(float(agree.mean()), 0.9,
                           "the normals do not face the way the triangles do")

    def test_the_gun_hangs_off_its_own_mounting_plate(self):
        """The gun is five pieces: a plate bolted to the wing, two arms, the turret and the barrel.
        The plate hangs off the scene root and the rest off a chain of hinge joints, so anything
        done to those joints and not to the plate leaves the gun floating under it. Forcing the
        aim used to do exactly that, by 0.357."""
        scene = r"MODELS\COMMON\SPACECRAFT\SHARED\WEAPONS\SHIPGUN.SCENE.MBIN"
        meshes = self.m._scene_meshes(scene)
        geos = self.m._geometry(sorted({g for g, *_ in meshes if g}))
        boxes = {}
        for g, h, world, cls, *_ in meshes:
            got = geos.get(g, {}).get(h)
            if got is None:
                continue
            p = got[0].astype(float) @ world[:3, :3].T + world[:3, 3]
            name = "base" if abs(world[1, 3]) < 1e-9 and p[:, 1].max() < 0.1 else "hung"
            lo, hi = p.min(0), p.max(0)
            if name in boxes:
                boxes[name] = (numpy.minimum(boxes[name][0], lo), numpy.maximum(boxes[name][1], hi))
            else:
                boxes[name] = (lo, hi)
        self.assertEqual(sorted(boxes), ["base", "hung"], "the gun did not come out in two parts")
        (alo, ahi), (blo, bhi) = boxes["base"], boxes["hung"]
        apart = numpy.maximum(numpy.maximum(alo - bhi, blo - ahi), 0)
        self.assertLess(float(apart.max()), 1e-6,
                        "the gun hangs clear of its own mounting plate")

    def test_a_cache_file_that_will_not_open_is_read_again(self):
        """A cache file cut short -- a crash or a full disk while it was being written -- used to
        take the whole ship down with it, and stay broken until the cache was cleared by hand.
        One was sitting in the cache here: swarmhive, 815,915 bytes and not a zip file."""
        geo = next(g for g, *_ in self.m.ship_meshes(0, "sentinel", ["_PIT_A"]) if g)
        path = self.m._cache_file(geo)
        self.assertTrue(self.m._geometry([geo]).get(geo), "nothing to break")
        with open(path, "wb") as f:
            f.write(b"this is not a zip file")
        got = self.m._geometry([geo])
        self.assertTrue(got.get(geo), "a cache file that will not open still fails the geometry")
        self.assertGreater(os.path.getsize(path), 1000, "the bad copy was not written over")

    def test_a_mesh_is_not_drawn_twice_in_the_same_place(self):
        """The freighter's cargo scene lists two of its containers at one spot. Drawn twice they
        only fight over which is in front, which flickers as the ship turns."""
        meshes = self.m.ship_meshes(1, "freighter")
        geos = self.m._geometry(sorted({g for g, *_ in meshes if g}))
        listed = sum(len(geos.get(g, {}).get(h, ([],))[0]) for g, h, *_ in meshes)
        drawn = sum(len(g[0]) for g in self.m.ship_model(1, "freighter")["groups"].values())
        self.assertLess(drawn, listed, "the repeated containers were drawn anyway")
        self.assertGreater(drawn, listed * 0.9, "far more than the repeats went missing")

    def test_a_half_finished_design_shows_a_whole_ship(self):
        """Picking one part must not hide every group the design has not chosen yet."""
        full = len(self.m.ship_meshes(0, "sentinel", []))
        one = self.m.ship_meshes(0, "sentinel", ["_PIT_A"])
        other = self.m.ship_meshes(0, "sentinel", ["_PIT_C"])
        self.assertGreater(len(one), 20, "one pick left almost nothing to draw")
        self.assertGreater(full, 20)
        self.assertNotEqual([m[1] for m in one], [m[1] for m in other], "the pick changed nothing")

    def test_a_part_on_an_unskinned_skeleton_still_draws(self):
        """The Iron Vulture's wings hang off joints but carry no skin, so their nodes place them."""
        lo, hi = self.m.ship_model(0, "hauler", ["_WINGS_S13XNEVER"], False)["bounds"]
        self.assertGreater(hi[0] - lo[0], 10, "only the centre drew: the wings were taken for a rig")

    def test_lower_detail_copies_are_left_out(self):
        for name in ("BodyLOD1", "WingsALOD2", "SUB3_Wings_GLOD3"):
            self.assertNotEqual(self.m.LOD_SUFFIX.search(name).group(1), "0")
        self.assertIsNone(self.m.LOD_SUFFIX.search("Body"))
        self.assertEqual(self.m.LOD_SUFFIX.search("WingsALOD0").group(1), "0")

    def test_every_ship_that_deploys_can_be_flown(self):
        """Every type that sets down must offer a flying pose -- the hauler, the bio ship and the
        sail ship included, all three of which this test used to assert could not."""
        for ship in ("sentinel", "fighter", "explorer", "shuttle", "hauler", "living", "solar"):
            self.assertTrue(self.m.ship_model("0x1", ship)["posable"], f"{ship} should fly")
        # A freighter has no landed state to take: the game ships no takeoff or landing anim for
        # one, because it never sets down.
        for ship in ("freighter", "capital_freighter"):
            self.assertFalse(self.m.ship_model("0x1", ship)["posable"],
                             f"{ship} never lands, so it has no flying pose to show")

    def test_the_hauler_folds_both_ends_of_its_gear_away(self):
        """Front and rear each animate separately, and the rear used to be left standing.

        Its anim scores 0.50 -- every one of its 8 joints is on the ship, but half of them are a
        second rig for the same legs under other names -- so a tight fit gate threw the whole
        thing out and the hauler flew with its back legs down.
        """
        from nms_procgen import anim
        loc = {}
        self.m.ship_meshes("0x1", "hauler", None, True, None, frozenset(), loc)
        ends = {a.path.rsplit("/", 1)[-1].split("_")[0] for _, a in anim._fitting("hauler", loc)}
        self.assertEqual(ends, {"landinggearfront", "landinggearrear"})
        posed = anim.ship_pose("hauler", True, loc)
        for leg in ("LGROOT_F", "LGMID_F", "LGROOT_R", "LGMID_R"):
            self.assertIn(leg, posed, f"{leg} was left where it stood")

    def test_a_joint_the_ship_puts_elsewhere_is_not_turned_about_its_anims_pivot(self):
        """The movement an anim stores is a turn about that joint's own pivot, so it may only be
        laid on a joint the ship puts in the same place.

        Both hauler gear anims carry a second rig for the legs -- LANDINGGEAR1_R beside LGROOT_R --
        whose rest pose sits over 2 units from anything on the ship. Turning those about a pivot
        2 units out swung a leg down through the floor, 2.6 below the ground.
        """
        from nms_procgen import anim
        loc = {}
        self.m.ship_meshes("0x1", "hauler", None, True, None, frozenset(), loc)
        posed = anim.ship_pose("hauler", True, loc)
        for stray in ("LANDINGGEAR1_R", "LANDINGGEAR2_R", "REARFLAP1"):
            self.assertIn(stray, loc, f"{stray} is meant to be a joint the ship carries")
            self.assertNotIn(stray, posed, f"{stray} was turned about a pivot the ship has not got")
        landed = self.m.ship_model("0x1", "hauler")["bounds"][0][1]
        flying = self.m.ship_model("0x1", "hauler", flying=True)["bounds"][0][1]
        self.assertGreater(flying, landed, "the hauler hangs lower flying than parked")

    def test_the_sail_ship_is_the_one_modelled_flying_not_parked(self):
        """Its scene has the mast up and the sails out, so for it the movement is the landing.

        The giveaway was the ground: every other type rests at y ~ 0 landed, and the sail ship
        alone hung 3.5 below it, because what was being shown as landed was the ship in flight.
        Three anims settle where the landing ends -- unfold the sails, go to low flight, or stand
        in the customiser, each played backwards -- and all three agree on the same pose.
        """
        from nms_procgen import anim
        self.assertIn("solar", anim.SCENE_IS_FLYING)
        for seed in ("0x1", "0xDEADBEEF", "0x5A5A5A5A"):
            loc = {}
            self.m.ship_meshes(seed, "solar", None, True, None, frozenset(), loc)
            self.assertTrue(anim._fitting("solar", loc), f"solar {seed}: no anim fits it")
            # Flying is the scene it came with; the movement belongs to the other state.
            self.assertFalse(anim.ship_pose("solar", True, loc), f"solar {seed}: flying moved it")
            self.assertTrue(anim.ship_pose("solar", False, loc), f"solar {seed}: nothing landed it")
            landed = self.m.ship_model(seed, "solar")["bounds"]
            flying = self.m.ship_model(seed, "solar", flying=True)["bounds"]
            self.assertLess(abs(landed[0][1]), 0.1, f"solar {seed} landed does not reach the ground")
            # Sails out is the taller ship, and much the taller: that is the whole point of them.
            self.assertGreater(flying[1][1] - flying[0][1], (landed[1][1] - landed[0][1]) * 2,
                               f"solar {seed}: the sails did not open")

    def test_the_flying_pose_bends_a_ship_without_breaking_it(self):
        """Flying moves the gear and wings only -- it must not tip, grow or tear the ship."""
        from nms_procgen import anim
        span = lambda p: float(numpy.linalg.norm(p.max(0) - p.min(0)))
        for ship in ("sentinel", "fighter", "explorer", "shuttle", "hauler", "living", "solar"):
            landed = self.m.ship_model("0x1", ship)
            self.assertTrue(landed["posable"], f"{ship} should offer a flying pose")
            flight = self.m.ship_model("0x1", ship, flying=True)
            lp = numpy.concatenate([p for p, *_ in landed["groups"].values()])
            fp = numpy.concatenate([p for p, *_ in flight["groups"].values()])
            self.assertEqual(lp.shape, fp.shape, f"{ship}: the pose changed the mesh itself")
            self.assertTrue(numpy.isfinite(fp).all(), f"{ship}: the flying pose broke vertices")
            moved = numpy.linalg.norm(fp - lp, axis=1)
            # Some ships only fold a small gear away, so what matters is that a part of the ship
            # visibly moves, not how much of it does.
            self.assertGreater(moved.max(), 0.1, f"{ship} did not move at all")
            self.assertGreater((moved > 1e-3).mean(), 0.002, f"{ship} barely moved a vertex")
            # An anim read in its own axes would turn the whole ship over and throw parts off; a
            # real deploy only folds pieces in, so the ship keeps its size. The sail ship is the
            # exception the others prove: opening a solar sail is meant to make it much bigger,
            # and it roughly quadruples in height, so it gets a bound of its own.
            grows = 2.0 if ship == "solar" else 1.4
            self.assertLess(span(fp), span(lp) * grows, f"{ship}: flying tipped it over or tore it apart")
            self.assertLess(moved.max(), span(lp), f"{ship}: a part flew off on its own")


class Designs(unittest.TestCase):
    """Saved designs: files that are checked before use, and seeds that really build the design."""

    def setUp(self):
        os.environ.pop("NMS_TOOL_CACHE", None)
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen", "webapp"))]:
            del sys.modules[mod]
        try:
            from webapp.routes import designer
        except Exception as e:
            self.skipTest(f"app not importable here: {e}")
        self.designs = designer

    def test_bad_design_files_are_refused(self):
        for bad in ({"ship": "banana", "want": ["_PIT_A"]}, {"ship": "sentinel", "want": ["_NOT_A_PART"]},
                    {"ship": "sentinel", "want": []}, ["not", "a", "design"]):
            with self.assertRaises(ValueError):
                self.designs.clean_design(bad)

    def test_a_known_seed_is_only_used_if_it_still_builds_the_design(self):
        # Built from the seed itself, so the test does not depend on any design file being shipped.
        from nms_procgen.generator import part_ids
        seed = "0x1234567890ABCDEF"
        want = part_ids(int(seed, 16), "sentinel")
        self.assertTrue(want, "the seed has no parts to build a design from")
        self.assertEqual(self.designs.matching_seed("sentinel", want, [seed]), seed)
        self.assertIsNone(self.designs.matching_seed("sentinel", want, ["0x1", "0x2"]))


class StoredShips(unittest.TestCase):
    """Ships put into storage. The game keeps them in their own list, each wrapping an ordinary
    ship entry under "Ownership", with the name it was stored under beside it."""

    HAULER = "MODELS/COMMON/SPACECRAFT/DROPSHIP/DROPSHIP_PROC.SCENE.MBIN"

    def setUp(self):
        for mod in [m for m in list(sys.modules) if m.startswith("nms_save")]:
            del sys.modules[mod]
        from nms_save import ships
        self.ships = ships

    def _save(self, archived):
        return {"BaseContext": {"PlayerStateData": {
            "ShipOwnership": [{"Name": "Flown", "Resource": {"Filename": self.HAULER,
                                                             "Seed": [True, "0x1"]}}],
            "ArchivedShipOwnership": archived}}}

    def _stored(self, name, seed="0x2"):
        return {"ArchivedName": name,
                "Ownership": {"Name": "Its own name",
                              "Resource": {"Filename": self.HAULER, "Seed": [True, seed]}}}

    def test_a_stored_ship_is_read_like_any_other(self):
        got = self.ships.list_archived(self._save([self._stored("Old Faithful")]))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].seed, "0x2")
        self.assertEqual(got[0].filename, self.HAULER)
        self.assertTrue(got[0].is_procedural)

    def test_the_name_it_was_stored_under_wins(self):
        """The game shows that name in the storage list, so it is the one the player knows it by."""
        got = self.ships.list_archived(self._save([self._stored("Old Faithful")]))
        self.assertEqual(got[0].name, "Old Faithful")

    def test_a_stored_ship_with_no_name_keeps_its_own(self):
        got = self.ships.list_archived(self._save([self._stored("")]))
        self.assertEqual(got[0].name, "Its own name")

    def test_empty_storage_slots_are_skipped_but_counted_for_position(self):
        save = self._save([{}, {"Ownership": {}}, self._stored("Third")])
        got = self.ships.list_archived(save)
        self.assertEqual([s.name for s in got], ["Third"])
        self.assertEqual(got[0].index, 2, "a stored ship must keep the slot it sits in")

    def test_a_save_from_before_storage_existed_is_not_an_error(self):
        save = {"BaseContext": {"PlayerStateData": {"ShipOwnership": []}}}
        self.assertEqual(self.ships.list_archived(save), [])

    def test_storage_does_not_disturb_the_flown_ships(self):
        save = self._save([self._stored("Old Faithful")])
        flown = self.ships.list_ships(save)
        self.assertEqual([s.name for s in flown], ["Flown"])


class ShipEquipment(unittest.TestCase):
    """A ship must carry the parts, mark and class of the type it actually is."""

    FIGHTER = "MODELS/COMMON/SPACECRAFT/FIGHTERS/FIGHTER_PROC.SCENE.MBIN"
    SENTINEL = "MODELS/COMMON/SPACECRAFT/SENTINELSHIP/SENTINELSHIP_PROC.SCENE.MBIN"

    def setUp(self):
        for mod in [m for m in list(sys.modules) if m.startswith("nms_save")]:
            del sys.modules[mod]
        from nms_save import ships
        self.ships = ships

    def _save(self, filename, tech):
        def inv(ids):
            return {"Slots": [{"Type": {"InventoryType": "Technology"}, "Id": "^" + i, "Amount": 1, "MaxAmount": 1,
                               "DamageFactor": 0.0, "FullyInstalled": True, "Index": {"X": n, "Y": 0}}
                              for n, i in enumerate(ids)],
                    "ValidSlotIndices": [{"X": x, "Y": y} for y in range(3) for x in range(6)],
                    "Class": {"InventoryClass": "C"},
                    "BaseStatValues": [{"BaseStatID": "^SHIP_DAMAGE", "Value": 1.0}]}
        entry = {"Name": "", "Resource": {"Filename": filename, "Seed": [True, "0x1"]},
                 "Inventory": inv([]), "Inventory_TechOnly": inv(tech), "Inventory_Cargo": inv([])}
        return {"BaseContext": {"PlayerStateData": {"ShipOwnership": [entry]}}}, entry

    def _ids(self, entry):
        return sorted(s["Id"].lstrip("^") for s in entry["Inventory_TechOnly"]["Slots"])

    def _stats(self, entry):
        return [s["BaseStatID"].lstrip("^") for s in entry["Inventory"]["BaseStatValues"]]

    def test_a_sentinel_gets_interceptor_parts_and_the_interceptor_mark(self):
        save, entry = self._save(self.SENTINEL, ["LAUNCHER", "SHIPJUMP1", "SHIPSHIELD", "SHIPGUN1"])
        self.assertTrue(self.ships.wrong_core_tech(entry), "fighter parts on a sentinel are a fault")
        self.ships.set_core_tech(save, 0, True)
        self.assertEqual(self._ids(entry), ["HYPERDRIVE_ROBO", "LAUNCHER_ROBO", "LIFESUP_ROBO",
                                            "SHIPGUN_ROBO", "SHIPJUMP_ROBO", "SHIPSHIELD_ROBO"])
        self.assertIn("ROBOT_SHIP", self._stats(entry), "the game's interceptor mark")
        self.assertEqual(entry["Inventory"]["Class"]["InventoryClass"], "S")
        self.assertEqual(self.ships.wrong_core_tech(entry), [])

    def test_turning_one_back_into_a_starship_undoes_all_of_it(self):
        save, entry = self._save(self.SENTINEL, ["LAUNCHER", "SHIPJUMP1"])
        self.ships.set_core_tech(save, 0, True)
        entry["Resource"]["Filename"] = self.FIGHTER
        self.ships.set_core_tech(save, 0, False)
        self.assertNotIn("LIFESUP_ROBO", self._ids(entry), "no Pilot Interface on an ordinary ship")
        self.assertNotIn("ROBOT_SHIP", self._stats(entry))
        self.assertEqual(self.ships.wrong_core_tech(entry), [])

    def test_stats_stay_inside_what_the_game_rolls(self):
        save, entry = self._save(self.FIGHTER, ["LAUNCHER"])
        try:
            now = self.ships.ship_stats(save, 0)
        except Exception as e:
            self.skipTest(f"game files not available: {e}")
        self.assertTrue(now["stats"], "a fighter has stats")
        first = now["stats"][0]
        with self.assertRaises(ValueError):
            self.ships.set_ship_stats(save, 0, {first["id"]: first["max"] + 50})
        best = self.ships.set_ship_stats(save, 0, ship_class="S", best=True)
        self.assertEqual(best["class"], "S")
        for st in best["stats"]:
            self.assertEqual(st["value"], st["max"], f"{st['name']} should be at its best")

    def test_a_missing_part_is_not_called_a_fault(self):
        """A starter ship with no hyperdrive is the player's business, not a fault to fix."""
        save, entry = self._save(self.FIGHTER, ["LAUNCHER", "SHIPJUMP1"])
        self.assertEqual(self.ships.wrong_core_tech(entry), [])

    def test_every_ship_takes_the_paint_set_it_was_given(self):
        """Interceptors were thought to take only metallic paint, so a recolour was snapped to
        that set. Checked in game 2026-10-23: an interceptor painted FREIGHTER black renders
        black, so the snap only cost the player true black, which metallic has not got."""
        for filename in (self.SENTINEL, self.FIGHTER):
            save, _ = self._save(filename, [])
            save["BaseContext"]["PlayerStateData"]["CharacterCustomisationData"] = [{} for _ in range(26)]
            got = self.ships.set_ship_paint(save, 0, primary=(0.0, 0.0, 0.0), palette_id="FREIGHTER")
            self.assertEqual(got["palette"], "FREIGHTER")
            paint = self.ships.get_ship_paint(save, 0)
            self.assertEqual([round(c, 3) for c in paint["primary"]], [0.0, 0.0, 0.0])


class GeneratorVectors(unittest.TestCase):
    """The part generator must keep reproducing known ships after a game update."""

    def test_known_ships_still_come_out_the_same(self):
        os.environ.pop("NMS_TOOL_CACHE", None)
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen"))]:
            del sys.modules[mod]
        from nms_procgen.generator import part_ids, stored_id
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "nms_procgen", "test_vectors.json")) as f:
            vectors = json.load(f)
        for t in vectors:
            alias = t.get("aliases", {})          # ids nms.center used before the game renamed them
            want = {stored_id(alias.get(p, p)) for p in t["parts"]}
            try:
                got = set(part_ids(int(str(t["seed"]), 16), t["ship"]))
            except Exception as e:
                self.skipTest(f"game files not available: {e}")
            self.assertLessEqual(want, got, f"{t['seed']} ({t['ship']}) lost {sorted(want - got)}")


class QuestNames(unittest.TestCase):
    """Quests must read as the game's own words, not as mission ids."""

    @classmethod
    def setUpClass(cls):
        from nms_save import quests
        cls.quests = quests
        try:
            quests.missions()
        except Exception as e:
            raise unittest.SkipTest(f"game files not available: {e}")

    def test_a_storyline_names_its_steps_apart(self):
        """The game gives a storyline one title for all of its steps, so the step's own log
        line is what tells them apart. Without it every row read "ACT1_STEP3"."""
        steps = ["ACT1_STEP3", "ACT1_STEP4", "ACT1_STEP5"]
        self.assertEqual({self.quests.title(s) for s in steps}, {"Alone Amidst the Stars"})
        lines = [self.quests.step_name(s) for s in steps]
        self.assertTrue(all(lines), f"a step has no line of its own: {lines}")
        self.assertEqual(len(set(lines)), len(lines), f"steps share a line: {lines}")

    def test_a_name_with_a_blank_in_it_is_kept(self):
        """Names the game completes as you play ("Trade Surge: %SYSTEM% System") used to be
        thrown away whole, leaving the mission id on screen."""
        for mid, want in (("TRADE_SURGE", "Trade Surge"), ("PP_BUI_KILL", "Sentinel Hunt"),
                          ("SENTINEL_CRASH", "Salvage Site")):
            self.assertEqual(self.quests.title(mid), want)

    def test_no_name_or_line_is_left_half_written(self):
        """Taking a blank out must not leave a gap, a stranded "of", or a lost subject."""
        for mid in self.quests.missions():
            for text in (self.quests.title(mid), self.quests.step_name(mid)):
                if not text:
                    continue
                self.assertNotIn("%", text, mid)
                self.assertNotIn("  ", text, mid)
                self.assertFalse(text[0].islower(), f"{mid}: {text!r}")
                self.assertFalse(text.rstrip().endswith((" of", " the", " from", " in")), f"{mid}: {text!r}")

    def test_most_of_the_games_quests_can_be_named(self):
        """A guard on the naming itself: if a game update moves the text, this drops."""
        named = sum(bool(self.quests.game_title(m)) for m in self.quests.missions())
        self.assertGreater(named, 1000)


class SentinelOverlay(unittest.TestCase):
    """A sentinel's second colour only shows on seeds whose overlay reads it."""

    @classmethod
    def setUpClass(cls):
        from nms_procgen import textures
        cls.textures = textures
        try:
            textures.palettes()
        except Exception as e:
            raise unittest.SkipTest(f"game files not available: {e}")

    def _overlay(self, seed):
        look = self.textures.ship_look(int(seed, 16), "sentinel")
        return next((t for t in look["textures"] if t["layer"] == "OVERLAY"), None)

    def test_the_overlay_layer_is_not_thrown_away(self):
        """Its options are tagged with a gameplay use, which merge() used to drop outright --
        so a sentinel picked no overlay at all and its trim could not be predicted."""
        self.assertIsNotNone(self._overlay("0xDABDF53F4A1E40C3"), "sentinel picked no overlay")

    def test_a_ship_offers_the_paint_slots_it_really_draws(self):
        """Checked in game 2026-10-23 against painting each slot a different colour: a hauler
        showed all five, the two-tone interceptor two, and the single-colour one just the body."""
        chan = lambda seed, ship: [c["alt"] for c in self.textures.paint_channels(int(seed, 16), ship)]
        self.assertEqual(len(chan("0x498F1B99E01FF550", "hauler")), 5)
        self.assertEqual(chan("0xDABDF53F4A1E40C3", "sentinel"), ["Primary", "Alternative1"])
        self.assertEqual(chan("0xDABDF53F4A1F41C3", "sentinel"), ["Primary"])

    def test_the_overlay_says_which_ships_can_take_a_trim(self):
        """Checked in game 2026-10-23: painted identically, the first renders blue hull with
        green pincers and the second comes out one colour. Only overlay "4" reads Alternative1."""
        two_tone = self._overlay("0xDABDF53F4A1E40C3")
        self.assertEqual((two_tone["palette"], two_tone["alt"]), ("Paint", "Alternative1"))
        single = self._overlay("0xDABDF53F4A1F41C3")
        self.assertNotEqual((single["palette"], single["alt"]), ("Paint", "Alternative1"))


class EmptyingTheLastSlot(unittest.TestCase):
    """A save with every ship slot full still has to be able to free one."""

    @staticmethod
    def _save(filled):
        def inv(used):
            return {"Slots": [{"a": 1}] if used else [], "ValidSlotIndices": [1] if used else [],
                    "BaseStatValues": [2] if used else [], "SpecialSlots": [3] if used else [],
                    "Class": {"InventoryClass": "C"}, "Width": 7 if used else 1, "Height": 5 if used else 1,
                    "StackSizeGroup": {"InventoryStackSizeGroup": "Ship" if used else "Default"}}

        def ship(used):
            return {"Name": "Mine" if used else "",
                    "Resource": {"Filename": "MODELS/X.SCENE.MBIN" if used else "", "AltId": "x" if used else "",
                                 "Seed": [True, "0xABC"] if used else [False, "0x0"],
                                 "ProceduralTexture": {"Samplers": [{"Options": []}] if used else []}},
                    "Inventory": inv(used), "Inventory_Cargo": inv(used), "Inventory_TechOnly": inv(used),
                    "InventoryLayout": {"Seed": [True, "0x7" if used else "0x1"], "Slots": 24 if used else 10},
                    "Location": 0, "Position": [0, 0, 0]}

        return {"BaseContext": {"PlayerStateData": {
            "ShipOwnership": [ship(i < filled) for i in range(12)],
            "CharacterCustomisationData": [{"CustomData": {}} for _ in range(26)],
            "ShipUsesLegacyColours": [True] * 12}}}

    def test_a_full_save_can_still_free_a_slot(self):
        """It used to refuse with "every ship slot is full", which is when you need it most --
        the only way left was to have the game destroy the ship from your freighter."""
        from nms_save import ships
        save = self._save(12)
        ships.remove_ship(save, 4)
        freed = save["BaseContext"]["PlayerStateData"]["ShipOwnership"][4]
        self.assertEqual(freed["Resource"]["Filename"], "")
        self.assertEqual(freed["Resource"]["Seed"], [False, "0x0"])
        self.assertEqual(freed["Name"], "")
        for key in ("Inventory", "Inventory_Cargo", "Inventory_TechOnly"):
            self.assertEqual(freed[key]["Slots"], [], key)
            self.assertEqual((freed[key]["Width"], freed[key]["Height"]), (1, 1), key)

    def test_it_still_copies_a_real_empty_slot_when_there_is_one(self):
        """The save's own shape beats anything built by hand, so a donor stays the first choice."""
        from nms_save import ships
        save = self._save(11)
        donor = save["BaseContext"]["PlayerStateData"]["ShipOwnership"][11]
        ships.remove_ship(save, 2)
        self.assertEqual(save["BaseContext"]["PlayerStateData"]["ShipOwnership"][2], donor)

    def test_what_it_builds_matches_what_the_game_writes(self):
        """Checked against a real save holding both shapes: identical, field for field."""
        from nms_save import ships
        save = self._save(11)
        entries = save["BaseContext"]["PlayerStateData"]["ShipOwnership"]
        self.assertEqual(ships._blanked(entries[0]), entries[11])


class RotationOrder(unittest.TestCase):
    """Scene transforms are euler angles, and the order they go in is not a free choice."""

    @classmethod
    def setUpClass(cls):
        from nms_procgen import anim, model3d
        cls.anim, cls.model3d = anim, model3d
        try:
            model3d._parsed("MODELS/COMMON/SPACECRAFT/SCIENTIFIC/ACCESSORIES/LANDINGGEAR/"
                            "LANDINGGEAR_POD.SCENE.MBIN")
        except Exception as e:
            raise unittest.SkipTest(f"game files not available: {e}")

    def _check(self, scene_path, anim_path, least):
        """A deploy anim holds the same joints as matrices. Where its first frame is the rest
        pose, the scene's own angles have to come out the same -- which pins the order."""
        import numpy
        sc = self.model3d._parsed(scene_path)
        raw = {}

        def walk(n):
            raw[n[1].upper()] = n[2]
            for c in n[4]:
                walk(c)

        walk(sc[1])
        frame = self.anim.pose_locals(anim_path, 0)
        # one axis reads the same in any order; only these tell the six apart
        multi = [k for k in frame if k in raw and sum(abs(raw[k][i]) > 1e-3 for i in range(3)) >= 2]
        self.assertGreaterEqual(len(multi), least, f"{scene_path}: too few multi-axis joints to judge")
        worst = max(numpy.abs(self.model3d._matrix(raw[k])[:3, :3] - frame[k][:3, :3]).max() for k in multi)
        self.assertLess(worst, 0.02, f"{scene_path}: rotation order is wrong (worst {worst:.3f})")

    def test_the_explorers_landing_gear_rig_reads_the_same_as_its_anim(self):
        self._check("MODELS/COMMON/SPACECRAFT/SCIENTIFIC/ACCESSORIES/LANDINGGEAR/LANDINGGEAR_POD.SCENE.MBIN",
                    "models/common/spacecraft/scientific/accessories/landinggear/anims/"
                    "landinggear_takeoff.anim.mbin", 7)

    def test_a_ship_sits_on_the_ground_landed_and_lifts_off_it_flying(self):
        """What the order being wrong looked like: the explorer's gear ended up 2 units below
        the ground when flying, in pieces, instead of folding up."""
        for ship, seed in (("explorer", "0x12345678ABCDEF01"), ("sentinel", "0xDABDF53F4A1E40C3"),
                           ("fighter", "0xA547AB958C97E439"), ("shuttle", "0x781F9C58D6645FA9")):
            landed = self.model3d.ship_model(seed, ship)["bounds"][0][1]
            flying = self.model3d.ship_model(seed, ship, flying=True)["bounds"][0][1]
            self.assertLess(abs(landed), 0.1, f"{ship} landed does not reach the ground")
            self.assertGreater(flying, landed - 0.01, f"{ship} hangs below its landed self when flying")


class HullTakesPaint(unittest.TestCase):
    """Half of all interceptor seeds colour their own hull, and the app has to say so."""

    @classmethod
    def setUpClass(cls):
        from nms_procgen import textures
        cls.textures = textures
        try:
            textures.palettes()
        except Exception as e:
            raise unittest.SkipTest(f"game files not available: {e}")

    def test_the_overlays_that_draw_their_own_body(self):
        """Watched in game 2026-10-25. Overlay 1: painted green, came back orange. Overlay 3:
        three ships, one bare, one green, one black -- all three kept black bodies, the green
        one showing it only on its pincers, which are the base coat and always take paint."""
        for seed in ("0xDBBDF53F4A1F40C3", "0xC6D38D577ACDE48D", "0xFC6F557EE9CCD022",  # overlay 1
                     "0x16D9A653A77D1710", "0xDABDF53F4A1F40C3", "0xDABDF43F4A1F40C3"):  # overlay 3
            self.assertFalse(self.textures.hull_takes_paint(int(seed, 16), "sentinel"), seed)

    def test_the_overlays_that_let_paint_through(self):
        """Overlay 2 went green in the same test; overlay 4 takes a separate trim as well. The
        last two are players' own seeds, both reported as painting the colour they wanted."""
        for seed in ("0xDABDF53F4B1F40C3", "0xDF8AC83A85E0A378",      # overlay 2, verified green
                     "0xDABDF53F4A1E40C3", "0xDABDF53F4A1F40C2",      # overlay 4
                     "0xB5049201BDF7B2B4", "0xC535CD22658F6F25"):     # players' own, painted fine
            self.assertTrue(self.textures.hull_takes_paint(int(seed, 16), "sentinel"), seed)

    def test_every_other_ship_type_paints_its_body(self):
        """Only the robot texture list puts a ship's body on a layer that may skip the paint."""
        for ship in ("fighter", "hauler", "explorer", "shuttle", "exotic", "solar"):
            self.assertTrue(self.textures.hull_takes_paint(0xFC6F557EE9CCD022, ship), ship)


class PaintableFilter(unittest.TestCase):
    """The search can insist on an interceptor seed that takes paint."""

    @classmethod
    def setUpClass(cls):
        from nms_procgen import textures
        cls.textures = textures
        try:
            textures.palettes()
        except Exception as e:
            raise unittest.SkipTest(f"game files not available: {e}")

    def test_the_quick_mask_agrees_with_reading_the_textures(self):
        """The mask takes the overlay option off the fourth draw rather than walking the
        texture lists. It has to give the same answer, or a search quietly filters on noise."""
        import numpy
        from nms_procgen import fastsearch
        seeds = numpy.random.default_rng(5).integers(0, 2 ** 63, size=250, dtype=numpy.uint64)
        with numpy.errstate(over="ignore"):
            quick = self.textures.paintable_mask(*fastsearch._state(seeds))
        slow = [self.textures.hull_takes_paint(int(s), "sentinel") for s in seeds]
        self.assertEqual(list(map(bool, quick)), slow)

    def test_a_filtered_search_only_returns_seeds_that_paint(self):
        from nms_procgen.fastsearch import fast_search
        found = [s for s, _ in fast_search("sentinel", ["_PIT_C"], (), 6, time_limit=40, paintable=True)]
        self.assertTrue(found, "no paintable seed found at all")
        for s in found:
            self.assertTrue(self.textures.hull_takes_paint(s, "sentinel"), f"0x{s:016X}")

    def test_the_black_search_returns_the_overlay_that_draws_black(self):
        """Every interceptor seen in game on overlay 3 has come out black, whatever colour the
        rest of its palette is -- including the one a player sent in as "pure black"."""
        from nms_procgen.fastsearch import fast_search
        found = [s for s, _ in fast_search("sentinel", ["_PIT_C"], (), 5, time_limit=40, overlay=["3"])]
        self.assertTrue(found, "no overlay-3 seed found at all")
        for s in found:
            self.assertEqual(self.textures.overlay_of(s), "3", f"0x{s:016X}")

    def test_the_seeds_watched_in_game_sit_where_the_overlay_says(self):
        """The four black ones all draw overlay 3 and the two orange ones overlay 1, which is
        what makes the option worth searching on at all."""
        for seed in ("0x16D9A653A77D1710", "0xDABDF53F4A1F40C3", "0xDABDF43F4A1F40C3"):
            self.assertEqual(self.textures.overlay_of(seed), "3", seed)
        for seed in ("0xC6D38D577ACDE48D", "0xDBBDF53F4A1F40C3"):
            self.assertEqual(self.textures.overlay_of(seed), "1", seed)


class SearchingManySeedsAtOnce(unittest.TestCase):
    """The search draws RNG states rather than seeds and spreads over worker processes."""

    def test_a_drawn_state_turns_back_into_its_own_seed(self):
        """Testing states instead of seeds is only sound if every state names one seed --
        otherwise the search reports hits that do not generate the ship it found."""
        import numpy
        from nms_procgen import fastsearch
        rng = numpy.random.default_rng(11)
        s0 = rng.integers(1, 1 << 32, size=5000, dtype=numpy.uint64)
        s1 = rng.integers(0, 1 << 32, size=5000, dtype=numpy.uint64)
        with numpy.errstate(over="ignore"):
            back = fastsearch._state(fastsearch._seed_of(s0, s1))
        self.assertTrue((back[0] == s0).all() and (back[1] == s1).all())

    def test_the_lookup_tables_pick_what_the_weights_say(self):
        """Groups compile to a gather instead of a searchsorted for speed. Same answer, or
        every search since is filtering on something other than what was asked for."""
        import numpy
        from nms_procgen import fastsearch
        from nms_procgen.generator import generate, option_weight, resolve_root
        from nms_procgen.mbin import load_descriptor
        root = load_descriptor(resolve_root("sentinel", None), None)
        for group in root:
            w = [option_weight(o) for o in group["opts"]]
            if not sum(w):
                continue
            cum = numpy.cumsum(w)
            lut = numpy.searchsorted(cum, numpy.arange(sum(w)), side="right")
            self.assertEqual(list(lut), [int(numpy.searchsorted(cum, v, side="right")) for v in range(sum(w))])
        want = [p for _, p in generate("0x16D9A653A77D1710", "sentinel")][:4]
        hits = [s for s, _ in fastsearch.fast_search("sentinel", want, (), 3, time_limit=30)]
        self.assertTrue(hits, "a four-part design should turn up inside half a minute")
        for s in hits:
            self.assertTrue(fastsearch.matches(s, "sentinel", set(want), set()), hex(s))

    def test_the_workers_find_the_same_ships_the_one_process_search_does(self):
        """A pool is only worth having if its hits stand up to the exact generator."""
        from nms_procgen import fastsearch
        from nms_procgen.generator import generate
        want = [p for _, p in generate("0x16D9A653A77D1710", "sentinel")][:4]
        stats = {}
        hits = [s for s, _ in fastsearch.fast_search("sentinel", want, (), 3, time_limit=45,
                                                     stats=stats, workers=2)]
        self.assertTrue(hits, f"nothing in {stats.get('tested', 0)} seeds across two workers")
        for s in hits:
            self.assertTrue(fastsearch.matches(s, "sentinel", set(want), set()), hex(s))

    def test_ships_passed_over_in_the_wrong_colour_are_counted(self):
        """A Stinger top flap over the narrow cockpit is black about one seed in twenty
        million -- 12 of 250 million watched. "Found 0" cannot tell that from a combination
        the game refuses outright, so the search counts what it passed over and the page
        quotes the count rather than calling anything impossible."""
        from nms_procgen import fastsearch, textures
        stats = {}
        hits = [s for s, _ in fastsearch.fast_search("sentinel", ["_TOPFLAP_A", "_PIT_C"], (), 1,
                                                     time_limit=20, stats=stats, overlay=["3"])]
        self.assertGreater(stats["wrong_colour"], 2000,
                           "these parts are common: plenty should go past in other colours")
        for s in hits:  # rare, but if one does turn up it has to be the colour asked for
            self.assertEqual(textures.overlay_of(s), "3", hex(s))

    def test_the_parts_count_is_taken_before_the_colour_filter(self):
        """It was taken after it, and only when paint or an overlay was asked for, so pinning
        a palette colour reported that nothing at all had the parts. That count is the only
        thing separating "too rare" from "the game will not do this", so it has to be there
        whenever a colour is.
        """
        from nms_procgen import fastsearch
        stats = {}
        list(fastsearch.fast_search("sentinel", ["_TOPFLAP_A"], (), 1, max_seeds=1 << 20,
                                    stats=stats, look={"primary": {0}}))
        self.assertGreater(stats["wrong_colour"], 0, "the seeds with the parts went uncounted")

    def test_measured_odds_see_what_the_weights_cannot(self):
        """Parts and colour come off one random stream, so they are not independent and the
        product of the groups' weights cannot price a colour. The weights call a Stinger flap
        with the Wide cockpit 1 seed in 6 either way; in black it is past 1 in a hundred
        million, and a user searched 100 billion seeds on the strength of the 6.
        """
        from nms_procgen import fastsearch
        cylon = fastsearch.measure("sentinel", ["_PIT_A", "_TOPFLAP_A"], overlay=["3"], seeds=1 << 22)
        wide = fastsearch.measure("sentinel", ["_PIT_B", "_TOPFLAP_A"], overlay=["3"], seeds=1 << 22)
        self.assertGreater(cylon["hits"], 0, "black under the Cylon cockpit is 1 in 24")
        self.assertLess(wide["hits"] * 1000, cylon["hits"], "the cockpit decides the colour")
        # The parts are equally common either way: it is only the colour the cockpit rules out.
        for m in (cylon, wide):
            self.assertTrue(m["colouring"])
            self.assertGreater(m["parts"], m["tested"] // 12)

    def test_measuring_a_design_with_no_colour_counts_the_design(self):
        from nms_procgen import fastsearch
        m = fastsearch.measure("sentinel", ["_PIT_A", "_TOPFLAP_A"], seeds=1 << 22)
        self.assertFalse(m["colouring"])
        self.assertEqual(m["parts"], m["hits"])     # nothing to be passed over by
        self.assertGreater(m["hits"], m["tested"] // 12)


class OriginsAreChecked(unittest.TestCase):
    """A seed reversed to a star system is a lead until the generator agrees."""

    @classmethod
    def setUpClass(cls):
        from nms_procgen import locate, systemgen
        cls.locate, cls.systemgen = locate, systemgen
        try:
            with systemgen.borrow() as sg:
                cls.ua = locate.pack_ua(116, 4, 1035, 0x4F)
                cls.sys = sg.system(cls.ua)
        except Exception as e:
            raise unittest.SkipTest(f"game files not available: {e}")

    def test_a_ship_the_system_really_makes_is_confirmed(self):
        seed = self.sys["ships"][0]["seed"]
        rows = self.locate.locate(seed)
        got = self.systemgen.confirm(seed, rows)
        self.assertTrue(any(int(r["ua"], 16) == self.ua and r.get("where") for r in got),
                        f"0x{seed:016X} lost its own system")

    def test_seeds_that_came_from_nowhere_say_so(self):
        """A player sent in two interceptor seeds and flew to the system the app named for one
        of them; a different ship was there. The reversal had invented it -- 45 of 400 random
        seeds do -- and both the galaxy byte and the generator rule it out."""
        for seed in ("0xFC6F557EE9CCD022", "0xC535CD22658F6F25"):
            rows = self.locate.locate(seed)
            self.assertEqual(self.systemgen.confirm(seed, rows), [], seed)

    def test_designer_seeds_do_not_invent_a_home(self):
        import random
        rnd, claimed = random.Random(4), 0
        for _ in range(400):
            seed = rnd.getrandbits(64)
            claimed += bool(self.systemgen.confirm(seed, self.locate.locate(seed)))
        self.assertEqual(claimed, 0, "made up a star system for a seed no system generates")


class OriginsWhenTheGameCannotRun(unittest.TestCase):
    """With the game's generator unreadable, a ship's origin is "blocked", never "no system makes
    this seed". The My Ships page has to load in that case, not fail as a whole."""

    def test_a_generator_that_cannot_run_is_blocked_not_empty(self):
        from unittest import mock
        from nms_procgen import locate, systemgen
        from nms_save import gamepath
        from nms_save.gamemeta import MetaError
        from webapp.routes import ships as ship_routes
        for failure in (gamepath.GamePathError("NMS.exe is locked (test)"), MetaError("no layout (test)")):
            with mock.patch.object(systemgen, "confirm", side_effect=failure), \
                    mock.patch.object(locate, "locate", return_value=[{"ua": "0x1"}]):
                rows, blocked = ship_routes._origin(0x1234, "fighter", None, 0)
            self.assertEqual(rows, [], repr(failure))
            self.assertTrue(blocked, repr(failure))

    def test_a_working_generator_is_not_blocked(self):
        from unittest import mock
        from nms_procgen import locate, systemgen
        from webapp.routes import ships as ship_routes
        found = [{"ua": "0x1", "where": "space station"}] * 5
        with mock.patch.object(systemgen, "confirm", return_value=found), \
                mock.patch.object(locate, "locate", return_value=[{"ua": "0x1"}]):
            rows, blocked = ship_routes._origin(0x1234, "fighter", None, 0)
        self.assertFalse(blocked)
        self.assertEqual(len(rows), 3)

    def test_a_fixed_model_or_a_seedless_ship_is_neither(self):
        from webapp.routes import ships as ship_routes
        self.assertEqual(ship_routes._origin(0x1234, None, None, 0), ([], False))
        self.assertEqual(ship_routes._origin(0, "fighter", None, 0), ([], False))


class OtherPeoplesPCs(unittest.TestCase):
    """The app has to work on a PC that is not the one it was built on."""

    def setUp(self):
        os.environ.pop("NMS_TOOL_CACHE", None)
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen", "webapp"))]:
            del sys.modules[mod]

    def test_the_game_is_found_without_being_told_where_it_is(self):
        from nms_save import gamepath
        os.environ.pop("NMS_DIR", None)
        gamepath.find.cache_clear()
        folder = gamepath.find()
        if not folder:
            self.skipTest("No Man's Sky is not installed here")
        self.assertTrue(gamepath.looks_like_game(folder))

    def test_a_folder_that_is_not_the_game_is_refused(self):
        from nms_save import gamepath
        self.assertFalse(gamepath.looks_like_game(tempfile.gettempdir()))
        with self.assertRaises(gamepath.GamePathError):
            gamepath.save_dir(tempfile.gettempdir())

    def test_part_data_is_taken_from_the_players_own_game(self):
        """Nothing from the game is shipped, so the parts must come out of their install."""
        cache = tempfile.mkdtemp(prefix="nmstest-")
        os.environ["NMS_TOOL_CACHE"] = cache
        try:
            for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen"))]:
                del sys.modules[mod]
            from nms_procgen import mbin
            mbin._BUNDLED = os.path.join(cache, "not-bundled")  # as in a build others download
            mbin.gamedata_dir.cache_clear()
            from nms_procgen.generator import all_parts
            try:
                groups = all_parts("sentinel")
            except Exception as e:
                self.skipTest(f"game files not available: {e}")
            self.assertIn("_PIT_", groups)
            self.assertTrue(os.path.isdir(os.path.join(cache, "gamedata", "models")))
        finally:
            os.environ.pop("NMS_TOOL_CACHE", None)
            shutil.rmtree(cache, ignore_errors=True)


class ShipTechIsLearned(Base):
    """Tech the tool puts on a ship must be marked known, or the game drops it on load."""

    def _save(self, filename):
        inv = lambda: {"Slots": [], "ValidSlotIndices": [{"X": x, "Y": 0} for x in range(12)],
                       "Class": {"InventoryClass": "C"}, "BaseStatValues": []}
        entry = {"Resource": {"Filename": filename, "Seed": [True, "0x0"]},
                 "Inventory": inv(), "Inventory_TechOnly": inv(), "Inventory_Cargo": inv()}
        return {"BaseContext": {"PlayerStateData": {
            "ShipOwnership": [entry], "KnownTech": [],
            "CharacterCustomisationData": [{} for _ in range(26)]}}}

    def test_sentinel_core_tech_is_added_to_known_tech(self):
        from nms_save import ships
        save = self._save("MODELS/COMMON/SPACECRAFT/SENTINELSHIP/SENTINELSHIP_PROC.SCENE.MBIN")
        ships.set_core_tech(save, 0, True)
        known = {k.lstrip("^") for k in save["BaseContext"]["PlayerStateData"]["KnownTech"]}
        self.assertTrue({"HYPERDRIVE_ROBO", "SHIPSHIELD_ROBO", "LIFESUP_ROBO"} <= known)

    def test_special_ship_tech_is_added_to_known_tech(self):
        from nms_save import ships
        save = self._save("")  # empty slot
        special = {"Name": "X", "Resource": {"Filename": "MODELS/X.SCENE.MBIN", "Seed": [True, "0x6"]},
                   "Inventory_TechOnly": {"Slots": [{"Id": "^SHIPLAS1"}, {"Id": "^UP_PULSE3"}]}}
        ships.install_special_ship(save, 0, special)
        known = {k.lstrip("^") for k in save["BaseContext"]["PlayerStateData"]["KnownTech"]}
        self.assertIn("SHIPLAS1", known)
        self.assertIn("UP_PULSE3", known)


class CrossPlatformPaths(unittest.TestCase):
    """Game/save discovery must work on Linux (Steam/Proton), not just Windows."""

    def test_looks_like_game_matches_folder_case_insensitively(self):
        from nms_save import gamepath
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "binaries"))            # lower-case, as a Linux install may be
            open(os.path.join(d, "binaries", "nms.exe"), "w").close()
            os.makedirs(os.path.join(d, "gamedata", "pcbanks"))
            self.assertTrue(gamepath.looks_like_game(d))
            self.assertFalse(gamepath.looks_like_game(os.path.join(d, "nope")))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_steam_libraries_includes_extra_drives_from_the_vdf(self):
        from nms_save import gamepath
        steam, extra = tempfile.mkdtemp(), tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(steam, "steamapps"))
            with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), "w") as f:
                f.write('"libraryfolders"{"0"{"path" "%s"}}' % extra.replace("\\", "\\\\"))
            orig = gamepath._steam_roots
            gamepath._steam_roots = lambda: [steam]
            try:
                libs = gamepath.steam_libraries()
            finally:
                gamepath._steam_roots = orig
            self.assertIn(steam, libs)
            self.assertIn(extra, libs)
        finally:
            shutil.rmtree(steam, ignore_errors=True)
            shutil.rmtree(extra, ignore_errors=True)

    def test_linux_save_roots_point_at_the_proton_prefix(self):
        from nms_save import gamepath, locator
        lib = tempfile.mkdtemp()
        try:
            pfx = os.path.join(lib, "steamapps", "compatdata", "275850", "pfx", "drive_c", "users",
                               "steamuser", "AppData", "Roaming", "HelloGames", "NMS", "st_1")
            os.makedirs(pfx)
            with open(os.path.join(pfx, "save.hg"), "wb") as f:
                f.write(b"x")
            keep_w, keep_libs = locator.WINDOWS, gamepath.steam_libraries
            locator.WINDOWS = False
            gamepath.steam_libraries = lambda: [lib]
            try:
                roots = locator.save_roots()
                saves = locator.find_saves()
            finally:
                locator.WINDOWS, gamepath.steam_libraries = keep_w, keep_libs
            self.assertTrue(any("compatdata" in r for r in roots), roots)
            self.assertEqual([s.slot_name for s in saves], ["save.hg"])
        finally:
            shutil.rmtree(lib, ignore_errors=True)


class BackupsAreKeptInCheck(unittest.TestCase):
    """Every write leaves a backup behind; prune_backups is what stops them piling up forever.

    It deletes the player's files, so what it will and will not touch is worth pinning down.
    """

    def setUp(self):
        from nms_save import save
        self.save = save
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "save3.hg")
        with open(self.path, "wb") as f:
            f.write(b"live save")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def backup(self, stamp):
        f = os.path.join(self.dir, "save3.hg.%s.bak" % stamp)
        with open(f, "wb") as fh:
            fh.write(b"old")
        return f

    def stamps(self, n):
        return [self.backup("202611%02d-120000-000000" % (d + 1)) for d in range(n)]

    def test_the_oldest_go_and_the_newest_stay(self):
        made = self.stamps(10)
        gone = self.save.prune_backups(self.path, keep=3)
        self.assertEqual(sorted(gone), sorted(made[:7]))
        left = self.save.backups_of(self.path)
        self.assertEqual(left, made[7:], "the three newest are the ones to keep")

    def test_keeping_zero_deletes_nothing_at_all(self):
        """0 is "keep every one". A save is always backed up before it is written, so there is
        no such thing as keeping none, and reading 0 that way would delete the lot."""
        made = self.stamps(5)
        self.assertEqual(self.save.prune_backups(self.path, keep=0), [])
        self.assertEqual(self.save.backups_of(self.path), made)

    def test_fewer_backups_than_the_limit_is_left_alone(self):
        made = self.stamps(2)
        self.assertEqual(self.save.prune_backups(self.path, keep=20), [])
        self.assertEqual(self.save.backups_of(self.path), made)

    def test_nothing_but_this_tools_own_backups_is_ever_deleted(self):
        """A .bak somebody else dropped in the save folder, or renamed so as to keep it, is not
        ours to remove -- and neither is the save itself or another slot's backups."""
        self.stamps(6)
        strangers = []
        for name in ("save3.hg.bak", "save3.hg.keepme.bak", "save3.hg.20261101-120000.bak",
                     "save3.hg.backup", "save4.hg.20260101-120000-000000.bak", "save3.hg"):
            f = os.path.join(self.dir, name)
            if not os.path.exists(f):
                with open(f, "wb") as fh:
                    fh.write(b"not mine")
            strangers.append(f)
        self.save.prune_backups(self.path, keep=1)
        for f in strangers:
            self.assertTrue(os.path.exists(f), "%s was deleted and should not have been" % f)

    def test_a_file_named_in_protect_survives_however_old_it_is(self):
        """What a restore passes in: the backup being restored from must not vanish mid-restore."""
        made = self.stamps(8)
        oldest = made[0]
        gone = self.save.prune_backups(self.path, keep=2, protect=[oldest])
        self.assertNotIn(oldest, gone)
        self.assertTrue(os.path.exists(oldest))

    def test_order_comes_from_the_name_not_the_modified_time(self):
        """shutil.copy2 hands a backup the save's own mtime, so every backup of one save can
        carry the same one. Sorting by mtime would then throw away an arbitrary set."""
        made = self.stamps(4)
        for f in made:                       # exactly what copy2 leaves behind
            os.utime(f, (1700000000, 1700000000))
        self.assertEqual(self.save.backups_of(self.path), made)
        self.save.prune_backups(self.path, keep=1)
        self.assertEqual(self.save.backups_of(self.path), made[-1:])

    def test_a_backup_that_will_not_delete_does_not_fail_the_tidy_up(self):
        made = self.stamps(4)
        import nms_save.save as mod
        real = mod.os.remove
        stuck = made[0]

        def fussy(f):
            if f == stuck:
                raise PermissionError("open in another program")
            return real(f)

        mod.os.remove = fussy
        try:
            gone = self.save.prune_backups(self.path, keep=1)
        finally:
            mod.os.remove = real
        self.assertNotIn(stuck, gone)
        self.assertEqual(sorted(gone), sorted(made[1:3]))
        self.assertTrue(os.path.exists(stuck))

    def test_a_write_makes_a_backup_and_tidies_up_in_one_go(self):
        """The whole point: nobody has to remember to do it."""
        from nms_save import codec, mapping
        raw = codec.encode(json.dumps(mapping.obfuscate({"Version": 1})), False, 0)
        with open(self.path, "wb") as f:
            f.write(raw)
        self.stamps(25)
        opened = self.save.open_save(self.path)
        keep = self.save.keep_count()
        fresh = opened.write()
        left = self.save.backups_of(self.path)
        self.assertEqual(len(left), keep, "a write should leave exactly the limit behind")
        self.assertIn(fresh, left, "and never the one it just made")

    def test_the_limit_is_the_players_and_survives_a_restart(self):
        from nms_save import gamepath
        keep_file = gamepath.SETTINGS
        d = tempfile.mkdtemp()
        gamepath.SETTINGS = os.path.join(d, "settings.json")
        gamepath.SETTINGS_DIR = d
        try:
            self.assertEqual(self.save.keep_count(), self.save.KEEP_BACKUPS)
            gamepath.remember("keep_backups", 5)
            self.assertEqual(self.save.keep_count(), 5)
            self.assertEqual(gamepath.setting("keep_backups"), 5)   # read back off disk
        finally:
            gamepath.SETTINGS = keep_file
            gamepath.SETTINGS_DIR = os.path.dirname(keep_file)
            shutil.rmtree(d, ignore_errors=True)


class WhoIsAboardTheFreighter(unittest.TestCase):
    """The aliens on a freighter are not in the save, so the home system is the only handle.

    Worth pinning down, because it is easy to assume a freighter carries a race the way a
    frigate does. It does not: the freighter is a filename and a seed, nothing more.
    """

    @staticmethod
    def _save(freighter=True):
        return {"BaseContext": {"PlayerStateData": {
            "CurrentFreighter": {"Filename": "MODELS/COMMON/SPACECRAFT/INDUSTRIAL/CAPITALFREIGHTER_PROC.SCENE.MBIN"
                                             if freighter else "",
                                 "Seed": [True, "0xABC"], "ProceduralTexture": {"Samplers": []}, "AltId": ""},
            "CurrentFreighterHomeSystemSeed": [False, "0x0"]}}}

    def test_a_freighter_carries_no_race_of_its_own(self):
        """A frigate has Race; a freighter has nowhere to put one, which is the whole finding."""
        from nms_save import ships
        d = self._save()
        self.assertNotIn("Race", d["BaseContext"]["PlayerStateData"]["CurrentFreighter"])
        self.assertEqual(sorted(ships.get_freighter(d)), ["filename", "home", "seed"])

    def test_moving_the_home_system_touches_nothing_else(self):
        from nms_save import ships
        d = self._save()
        before = json.dumps(d, sort_keys=True)
        ships.set_freighter_home(d, 0x40000000000)
        self.assertEqual(d["BaseContext"]["PlayerStateData"]["CurrentFreighterHomeSystemSeed"],
                         [True, "0x40000000000"])
        # the look, the seed and the model are not the home system's business
        d["BaseContext"]["PlayerStateData"]["CurrentFreighterHomeSystemSeed"] = [False, "0x0"]
        self.assertEqual(json.dumps(d, sort_keys=True), before)

    def test_a_save_with_no_freighter_is_refused_rather_than_given_one(self):
        from nms_save import ships
        with self.assertRaises(ValueError):
            ships.set_freighter_home(self._save(freighter=False), 1)

    def test_a_region_holds_more_than_one_race_to_choose_from(self):
        """The picker is only worth offering if the races really are mixed together nearby."""
        from nms_save import gamepath
        try:
            gamepath.require()
        except Exception as e:
            self.skipTest(f"game files not available: {e}")
        from nms_procgen.exeaddr import AddressError
        from nms_procgen import locate, systemgen
        try:                          # generating a system needs addresses out of NMS.exe, and
            with systemgen.borrow():  # a game patch can move those; not what this is testing
                pass
        except AddressError as e:
            self.skipTest(f"NMS.exe has moved since this was reversed: {e}")
        here = locate.unpack_ua(locate.pack_ua(-82, 9, -1720, 389))
        found = {}
        with systemgen.borrow() as sg:
            for index in range(40):
                at = locate.pack_ua(here["x"], here["y"], here["z"], index, here["galaxy"])
                try:
                    found.setdefault(sg.system(at, planets=False)["race"], at)
                except Exception:
                    continue
        self.assertGreaterEqual(len(set(found) - {"none"}), 2,
                                f"only found {sorted(found)} in 40 systems of one region")
        for race, at in found.items():
            self.assertEqual(locate.unpack_ua(at)["galaxy"], 0)


class MultiToolsGenerateLikeShips(unittest.TestCase):
    """A multi-tool is grown from a seed the same way a ship is, out of the same kind of file.

    That is the whole reason the Designer's machinery works on one, so it is worth holding in
    place: if the part tree, the generator or the geometry stopped taking a multi-tool, the
    builder on the Multi-tools page would quietly have nothing behind it.
    """

    def setUp(self):
        from nms_save import gamepath
        try:
            gamepath.require()
        except Exception as e:
            self.skipTest(f"game files not available: {e}")

    def test_both_designable_tools_are_known_to_the_generator(self):
        from nms_procgen import ROOTS
        for kind in ("multitool", "staff"):
            self.assertIn(kind, ROOTS, f"{kind} is not a thing the generator can grow")
            self.assertIn("weapons/multitool", ROOTS[kind])

    def test_a_seed_grows_a_whole_tool_out_of_the_games_own_parts(self):
        from nms_procgen import explain
        for seed in ("0x1", "0xDEADBEEF"):
            groups = list(explain(seed, "multitool"))
            self.assertGreater(len(groups), 8, f"{seed} grew almost nothing")
            ids = {pid for _, _, pid, _, _ in groups}
            # the pieces a multi-tool is actually made of, not ship parts under another name
            self.assertTrue(any(i.startswith("_BARREL_") for i in ids), ids)
            self.assertTrue(any(i.startswith("_GRIP_") or i.startswith("_SGRIP_") for i in ids), ids)

    def test_two_seeds_do_not_make_the_same_tool(self):
        from nms_procgen import generate
        a = {pid for _, pid in generate("0x1", "multitool")}
        b = {pid for _, pid in generate("0xDEADBEEF", "multitool")}
        self.assertNotEqual(a, b)

    def test_a_tool_draws_as_a_handheld_thing_not_a_starship(self):
        """Scale is the quick tell that the right geometry was found: a multi-tool is well
        under a metre, where the smallest ship is several."""
        from nms_procgen import model3d
        for kind, longest in (("multitool", 1.5), ("staff", 5.0)):
            m = model3d.ship_model("0xDEADBEEF", kind)
            self.assertTrue(m["groups"], f"{kind} drew nothing")
            lo, hi = m["bounds"]
            span = max(hi[i] - lo[i] for i in range(3))
            self.assertGreater(span, 0.1, f"{kind} came out with no size at all")
            self.assertLess(span, longest, f"{kind} is {span:.1f} across -- that is ship-sized")

    def test_a_staff_is_the_long_one(self):
        from nms_procgen import model3d
        def length(kind):
            lo, hi = model3d.ship_model("0x1", kind)["bounds"]
            return max(hi[i] - lo[i] for i in range(3))
        self.assertGreater(length("staff"), length("multitool") * 2)

    def test_the_designer_does_not_offer_what_does_not_go_in_a_ship_slot(self):
        """The Designer ends in "put this in slot N". A tool and a freighter end elsewhere."""
        from webapp.routes.designer import NOT_FLOWN
        for kind in ("multitool", "staff", "freighter", "capital_freighter"):
            self.assertIn(kind, NOT_FLOWN)

    def test_the_fixed_shaped_tools_are_left_out_on_purpose(self):
        """Royal, sentinel, atlas and the rest carry one option per group, so there is nothing
        in them to design. If the game ever gives them a real tree this will say so."""
        from nms_procgen import mbin
        base = "models/common/weapons/multitool/"

        def size(name):
            def count(nodes):
                g = o = 0
                for grp in nodes:
                    g += 1
                    for opt in grp["opts"]:
                        o += 1
                        for kid in opt.get("kids") or []:
                            a, b = count(kid)
                            g += a
                            o += b
                return g, o
            return count(mbin.load_descriptor(base + name + ".descriptor.mbin"))

        self.assertGreater(size("multitool")[1], 200)
        self.assertGreater(size("staffmultitool")[1], 20)
        for fixed in ("royalmultitool", "sentinelmultitool", "atlasmultitool", "retromultitool"):
            self.assertLess(size(fixed)[1], 10, f"{fixed} has grown a tree worth offering")


class AMultiToolIsPaintedNotPlated(unittest.TestCase):
    """The spacecraft naming rules read a multi-tool exactly wrong, and it showed.

    A ship's GUN and TRIM are bare metal fittings. A multi-tool is a gun made of trim, so its
    two biggest surfaces -- GUNBASE_MAT and MULTITOOLTRIM_MAT -- were both drawn flat grey,
    and every tool came out the same colour whatever its seed. The game's own texture lists say
    otherwise: MULTITOOLBASE carries PAINT1 and PAINT2 off the Paint palette.
    """

    def setUp(self):
        from nms_save import gamepath
        try:
            gamepath.require()
        except Exception as e:
            self.skipTest(f"game files not available: {e}")
        from nms_procgen import model3d, textures
        self.m, self.t = model3d, textures

    def test_the_body_and_the_trim_both_take_paint(self):
        """Neither is plated metal, and the big one is the body whatever it is called.

        MULTITOOLTRIM_MAT carries about 97% of a tool's geometry, so despite the name it is
        the body and takes the main colour; GUNBASE_MAT is the small plate under it.
        """
        mats = {os.path.basename(x): x for x in self.t.ship_materials("0xDEADBEEF", "multitool")}
        self.assertEqual(self.m.mat_class(mats["MULTITOOLTRIM_MAT.MATERIAL.MBIN"]), "paint")
        self.assertEqual(self.m.mat_class(mats["GUNBASE_MAT.MATERIAL.MBIN"]), "secondary")
        share = {}
        for key, val in self.m.ship_model("0xDEADBEEF", "multitool")["groups"].items():
            share[key[0]] = share.get(key[0], 0) + val[0].shape[0]
        total = sum(share.values())
        self.assertGreater(share.get("paint", 0) / total, 0.5,
                           "most of a tool should be drawn in its main colour")

    def test_a_tool_is_drawn_in_two_colours_the_way_the_game_gives_it(self):
        for seed in ("0x1", "0xDEADBEEF", "0xCAFEBABE"):
            classes = {k[0] for k in self.m.ship_model(seed, "multitool")["groups"]}
            self.assertIn("paint", classes, seed)
            self.assertIn("secondary", classes, f"{seed}: only one paint colour reaches the tool")

    def test_the_seed_really_changes_the_colours(self):
        """It used to not matter which seed you asked for: every tool came out the same grey."""
        seen = set()
        for seed in ("0x1", "0xDEADBEEF", "0xCAFEBABE"):
            look = self.t.ship_look(seed, "multitool")["colours"]
            seen.add((tuple(look["primary"]["rgb"]), tuple(look["secondary"]["rgb"])))
        self.assertEqual(len(seen), 3, "three seeds gave fewer than three colour schemes")

    def test_no_ship_material_can_reach_the_multi_tool_rules(self):
        """The rules are scoped by folder, which is what keeps a well-tested ship untouched."""
        from nms_procgen.generator import ROOTS, TOOLS
        checked = 0
        for ship in [k for k in ROOTS if k not in TOOLS]:
            for mat in self.t.ship_materials("0xDEADBEEF", ship):
                checked += 1
                self.assertIsNone(self.m.TOOL_DIR.search(mat.replace("\\", "/").upper()),
                                  f"{ship}: {mat} would be judged as a multi-tool")
        self.assertGreater(checked, 200, "hardly any ship materials were checked")

    def test_a_tool_is_not_drawn_twice_over_itself(self):
        import numpy as np
        from collections import Counter
        for kind in ("multitool", "staff"):
            meshes = self.m.ship_meshes("0xDEADBEEF", kind)
            self.assertTrue(meshes, f"{kind} drew nothing")
            seen = Counter((g, h, np.round(w, 4).tobytes()) for g, h, w, c, *rest in meshes)
            twice = [k[0] for k, n in seen.items() if n > 1]
            self.assertFalse(twice, f"{kind} draws these on top of themselves: {twice[:3]}")


class ReshapingAMultiTool(unittest.TestCase):
    """Writing a built tool back: the seed decides the shape, the model decides the kind."""

    @staticmethod
    def _save():
        return {"BaseContext": {"PlayerStateData": {"ActiveMultioolIndex": 0, "Multitools": [
            {"Name": "Mine", "Seed": [True, "0xABC"], "Layout": {"Seed": [True, "0xABC"]},
             "Resource": {"Filename": "MODELS/COMMON/WEAPONS/MULTITOOL/MULTITOOL.SCENE.MBIN"},
             "Store": {"Class": {"InventoryClass": "S"}, "Slots": [1], "ValidSlotIndices": [1, 2]}}]}}}

    def test_a_new_seed_reshapes_the_tool_and_leaves_the_rest_alone(self):
        from nms_save import extras
        d = self._save()
        extras.edit_multitool(d, 0, seed="0x1234")
        m = d["BaseContext"]["PlayerStateData"]["Multitools"][0]
        self.assertEqual(m["Seed"], [True, "0x0000000000001234"])
        self.assertEqual(m["Layout"]["Seed"], m["Seed"], "the layout seed follows the tool's")
        self.assertEqual(m["Name"], "Mine")
        self.assertEqual(m["Store"]["Class"]["InventoryClass"], "S")
        self.assertEqual(m["Store"]["ValidSlotIndices"], [1, 2])

    def test_changing_the_kind_writes_the_other_model(self):
        from nms_save import extras
        d = self._save()
        extras.edit_multitool(d, 0, model="staff")
        self.assertEqual(d["BaseContext"]["PlayerStateData"]["Multitools"][0]["Resource"]["Filename"],
                         extras.TOOL_MODELS["staff"])

    def test_an_unknown_kind_is_refused_rather_than_written(self):
        from nms_save import extras
        d = self._save()
        with self.assertRaises(ValueError):
            extras.edit_multitool(d, 0, model="royal")
        self.assertEqual(d["BaseContext"]["PlayerStateData"]["Multitools"][0]["Resource"]["Filename"],
                         extras.TOOL_MODELS["multitool"], "a refused model must not be half-written")

    def test_every_model_this_offers_is_a_kind_the_generator_can_grow(self):
        from nms_save import extras
        from nms_procgen import ROOTS
        for kind, path in extras.TOOL_MODELS.items():
            self.assertIn(kind, ROOTS)
            self.assertEqual(path.lower().replace("models/", "", 1).replace(".scene.mbin", ""),
                             ROOTS[kind].replace("models/", "", 1).replace(".descriptor.mbin", ""))


class ThePlanetOffsetSurvivesTheInstructionGoingAway(unittest.TestCase):
    """pg_off used to be read off one instruction, and a game patch deleted it.

    The November 2026 build reaches the planet data through an index instead, so there is no
    `mov rcx,[rax+pg]` left anywhere in planet_sentinels and the old read failed outright --
    taking star systems, the system view, the freighter finder and the crew-race picker with
    it. It is now read off what the game does with the value instead: load the generator owner,
    add this offset. The offset itself did not change.
    """

    def setUp(self):
        from nms_save import gamepath
        try:
            gamepath.require()
        except Exception as e:
            self.skipTest(f"game files not available: {e}")
        from nms_procgen import exeaddr
        self.E = exeaddr
        self.img = exeaddr._Image(os.path.join(gamepath.require(), "Binaries", "NMS.exe"))

    def test_the_offset_is_found_without_its_own_instruction(self):
        a = {}
        for k in ("gen", "planet_sentinels"):
            a[k], _ = self.E._locate(self.img, k)
        owner = self.E._disp(self.img, a, "owner_slot")
        pg = self.E._pg_from_owner(self.img, owner)
        self.assertIsNotNone(pg, "nothing adds a clear favourite to the generator owner")
        self.assertGreater(pg, 0x100000, "a planet block sits a long way into the owner")

    def test_it_agrees_with_whatever_the_exe_itself_says(self):
        """Where the old instruction is still there, both ways must give the same answer."""
        a = self.E.resolve()
        pg = self.E._pg_from_owner(self.img, a["owner_slot"])
        self.assertEqual(pg, a["pg_off"])

    def test_the_winner_wins_clearly_rather_than_narrowly(self):
        """A wrong offset here does not fail, it quietly generates the wrong star systems, so
        the offset that wins has to win by a mile. On the 2026-11 build it is 31 sites to 8."""
        import re
        import struct as _s
        from collections import Counter
        a = {}
        for k in ("gen", "planet_sentinels"):
            a[k], _ = self.E._locate(self.img, k)
        owner = self.E._disp(self.img, a, "owner_slot")
        pat = re.compile(re.escape(_s.pack("<i", owner)) + rb"\x48\x81[\xc0-\xc7](....)", re.S)
        tally = Counter(_s.unpack("<i", m.group(1))[0] for m in pat.finditer(self.img.text))
        ranked = tally.most_common(2)
        self.assertGreaterEqual(self.E.PG_MARGIN, 2)
        self.assertEqual(ranked[0][0], self.E._pg_from_owner(self.img, owner))
        if len(ranked) > 1:
            self.assertGreaterEqual(ranked[0][1], ranked[1][1] * self.E.PG_MARGIN,
                                    f"only {ranked[0][1]} against {ranked[1][1]}: too close to call")

    def test_the_systems_it_generates_are_the_ones_from_before_the_patch(self):
        """Recorded on 2026-11-20, from the build before the instruction went away."""
        from nms_procgen import systemgen, locate
        from nms_procgen.exeaddr import AddressError
        was = {"118509948FAE": "Gek", "118209948FAE": "Vy'keen",
               "118909948FAE": "none", "117F09948FAE": "Korvax"}
        try:
            with systemgen.borrow() as sg:
                for glyphs, race in was.items():
                    self.assertEqual(sg.system(locate.parse_address(glyphs), planets=False)["race"],
                                     race, f"{glyphs} generates a different race than it used to")
                home = sg.system(0x1850009948FAE, planets=False)
        except AddressError as e:
            self.skipTest(f"NMS.exe has moved again: {e}")
        self.assertEqual(home["race"], "Gek")
        fleet = {s["seed"] for s in home["ships"] if s["kind"] == "freighter fleet"}
        for seed in (0x8A2B3C1429747B61, 0x9DC08E237B2FDC27, 0x19FD2CD1229AB321, 0x0EA74A66F7F5E5A3):
            self.assertIn(seed, fleet, "the freighter fleet is not the one it was")


class EveryToolTheGameBuildsIsHere(unittest.TestCase):
    """The page used to offer two multi-tools: the standard one and the staff. The game has
    sixteen models, and the rest were as reachable as those two all along -- same kind of
    description, same generator, same scene."""

    def test_each_one_generates_and_draws(self):
        from nms_procgen import generator, model3d
        for kind in generator.TOOLS:
            parts = generator.generate(0xDEADBEEF, kind)
            self.assertTrue(parts, f"{kind} chose no parts")
            model = model3d.ship_model(0xDEADBEEF, kind)
            verts = sum(len(g[0]) for g in model["groups"].values())
            self.assertGreater(verts, 2000, f"{kind} drew almost nothing")
            lo, hi = model["bounds"]
            size = max(hi[i] - lo[i] for i in range(3))
            self.assertTrue(0.3 < size < 6, f"{kind} came out {size:.2f} across, which is no tool")

    def test_the_model_each_one_writes_is_the_model_it_draws(self):
        """A save holds a path; the page draws from the description beside it. If those two ever
        come apart you get one tool in the preview and a different one in the game."""
        from nms_procgen.generator import ROOTS, TOOLS
        from nms_save.extras import TOOL_MODELS
        self.assertEqual(sorted(TOOL_MODELS), sorted(TOOLS))
        for kind in TOOLS:
            want = "MODELS/" + ROOTS[kind][len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")
            self.assertEqual(TOOL_MODELS[kind], want, kind)

    def test_a_ship_slot_is_not_offered_a_multi_tool(self):
        """The list of models a ship can be given used to include the multi-tool and the staff."""
        from webapp.common import SHIP_MODELS
        from nms_procgen.generator import TOOLS
        for kind in TOOLS:
            self.assertNotIn(kind, SHIP_MODELS)

    def test_the_two_sentinel_files_really_are_one_shape(self):
        """Why only one of them is offered: different file, same vertices, same textures."""
        import hashlib
        import numpy as np
        from nms_procgen import model3d
        fp = []
        for kind in ("sentinel_tool", "sentinel_tool_b"):
            groups = model3d.ship_model(0xDEADBEEF, kind)["groups"]
            d = hashlib.sha1()
            for key in sorted(groups):
                d.update(str(key).encode())
                d.update(np.ascontiguousarray(groups[key][0].round(5)).tobytes())
            fp.append(d.hexdigest())
        self.assertEqual(fp[0], fp[1])

    def test_which_ones_have_anything_to_design(self):
        """Offering a seed search for a tool with nothing to choose would search for nothing."""
        from nms_procgen.generator import choices_in
        self.assertGreater(choices_in("multitool"), 50)
        self.assertGreater(choices_in("staff"), 0)
        self.assertEqual(choices_in("gravity_gun"), 0)


class NothingTheGameIsHidingGetsDrawn(unittest.TestCase):
    """Two things in the tool scenes are not part of the tool: the ghost the game's own builder
    shows where a staff piece is missing, and the mode icons for the mode the tool is not in."""

    def test_an_empty_staff_slot_draws_nothing(self):
        from nms_procgen import generator, model3d
        empty = [s for s in range(60) if any("EMPTY" in p for _, p in generator.generate(s, "staff"))]
        self.assertTrue(empty, "no staff seed in the first sixty leaves a slot empty")
        for seed in empty[:6]:
            for cls, tex in model3d.ship_model(seed, "staff")["groups"]:
                self.assertNotIn("HOLOGRAM", tex.upper(), f"staff {seed} is wearing a ghost")

    def test_the_ghost_was_the_biggest_thing_on_the_staff(self):
        """Not a small blemish: the head's ghost alone outweighed the staff it hung over."""
        from nms_procgen import model3d
        holo = [m for m in model3d._parsed("MODELS/COMMON/WEAPONS/MULTITOOL/STAFFMULTITOOL.SCENE.MBIN")[1][4]]
        self.assertTrue(holo)   # the scene still carries them; we simply do not draw them
        verts = sum(len(g[0]) for g in model3d.ship_model(0x55907B79D95B675B, "staff")["groups"].values())
        self.assertLess(verts, 12000, "a staff with two empty slots is drawing something large")

    def test_only_one_firing_mode_is_lit(self):
        """Both sets were drawn, so two lit icons fought over the same two patches of the body."""
        from nms_procgen import model3d
        seen = 0
        for seed in (1, 2, 3, 0xDEADBEEF, 0xCAFEBABE, 0x55907B79D95B675B):
            icons = {t.upper().split("/")[-1] for _, t in model3d.ship_model(seed, "multitool")["groups"]
                     if "MODESELECT" in t.upper()}
            seen += bool(icons)
            self.assertFalse({"MODESELECT.BON.DDS", "MODESELECT.LON.DDS"} <= icons,
                             f"{seed:#x}: both modes are lit at once")
        self.assertTrue(seen, "no tool drew its mode icons at all")

    def test_no_ship_can_be_touched_by_either_rule(self):
        """Both rules are blind to ships, which is why they are safe to apply everywhere: no ship
        scene, or anything one references, carries a hologram or a second firing mode."""
        from nms_procgen import model3d
        from nms_procgen.generator import ROOTS, TOOLS
        checked = 0

        def walk(node, seen, depth):
            nonlocal checked
            typ, name, _, attrs, kids = node
            checked += 1
            self.assertFalse(model3d.MODE_UNLIT.match(name), name)
            self.assertIsNone(model3d.PLACEHOLDER_MAT.search(attrs.get("MATERIAL", "").upper()),
                              attrs.get("MATERIAL"))
            if typ == "REFERENCE" and attrs.get("SCENEGRAPH") and depth < 4:
                path = model3d._scene_path(attrs["SCENEGRAPH"])
                if path not in seen:
                    seen.add(path)
                    sub = model3d._parsed(path)
                    if sub:
                        walk(sub[1], seen, depth + 1)
            for k in kids:
                walk(k, seen, depth)

        for ship in [k for k in ROOTS if k not in TOOLS]:
            root = "MODELS/" + ROOTS[ship][len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")
            scene = model3d._parsed(root)
            if scene:
                walk(scene[1], set(), 0)
        self.assertGreater(checked, 2000, "hardly any ship nodes were looked at")


class ToolPartsAreCalledWhatTheyAre(unittest.TestCase):
    """The game's own word for a group of parts is an abbreviation with the shape of a filename:
    _LSIDEACC_, _B33FACC_, _TS5A_. Those are what the builder used to show."""

    NAMED = ("multitool", "staff", "atlantid", "sentinel_tool", "staff_npc", "fishing_rod")

    def groups_of(self, kind):
        from nms_procgen.generator import ROOTS
        from nms_procgen.mbin import load_descriptor
        out = []

        def walk(gs):
            for g in gs:
                out.append(g)
                for o in g["opts"]:
                    for k in o["kids"]:
                        walk(k)
        walk(load_descriptor(ROOTS[kind]))
        return out

    def test_every_group_of_every_named_tool_has_a_plain_name(self):
        from webapp.common import part_names
        for kind in self.NAMED:
            names = part_names(kind)
            missing = sorted({g["type"] for g in self.groups_of(kind) if g["type"].upper() not in names})
            self.assertEqual(missing, [], f"{kind} has groups with no name of their own")

    def test_no_choice_reads_back_as_a_raw_id(self):
        from webapp.common import option_label, part_names
        for kind in self.NAMED:
            names = part_names(kind)
            for g in self.groups_of(kind):
                for o in g["opts"]:
                    label = option_label(names, g["type"], o["id"])
                    self.assertNotIn("_", label, f"{kind}: {o['id']} still reads as an id")
                    self.assertFalse(label.isupper(), f"{kind}: {o['id']} reads as shouting")

    def test_the_names_say_which_side_of_the_tool_a_part_is_on(self):
        """Measured, not guessed: everything the game calls L sits on +X, and the one group it
        calls R sits at the mirror of it."""
        import numpy as np
        from nms_procgen import model3d
        scene = model3d._parsed("MODELS/COMMON/WEAPONS/MULTITOOL/MULTITOOL.SCENE.MBIN")
        geo, where = scene[0], {}

        def walk(n, world):
            typ, name, t, attrs, kids = n
            world = world @ model3d._matrix(t)
            if typ == "MESH" and attrs.get("HASH"):
                where.setdefault(name.upper(), []).append((int(attrs["HASH"]), world.copy()))
            for k in kids:
                walk(k, world)
        walk(scene[1], np.eye(4))
        meshes = model3d._geometry([geo])

        def side(node):
            pts = [meshes[geo][h][0] @ w[:3, :3].T + w[:3, 3] for h, w in where[node]
                   if meshes.get(geo, {}).get(h) is not None]
            return float(np.concatenate(pts).mean(0)[0])
        self.assertGreater(side("_LSIDEACC_6"), 0.02, "the L parts are not where the names say")
        self.assertLess(side("_LS6R_1"), -0.02, "the R part is not on the other side")


class AToolKnowsWhatKindItIs(unittest.TestCase):
    """What a tool is called. The first eight names are the game's own, out of its language
    files; the rest go by their model file because the game has no word for them."""

    def test_the_game_still_calls_them_these_things(self):
        try:
            from nms_save import quests
            words = quests.strings()
        except Exception as e:
            self.skipTest(f"language files not available: {e}")
        for key, word in (("BASESTATS_PISTOL_L", "Pistol"), ("BASESTATS_RIFLE_L", "Rifle"),
                          ("BASESTATS_PRISTINE_L", "Experimental"), ("BASESTATS_ALIEN_L", "Alien"),
                          ("BASESTATS_ROYAL_L", "Exotic"), ("BASESTATS_ROBOGUN_L", "Sentinel"),
                          ("BASESTATS_ATLASGUN_L", "Atlantid"), ("BASESTATS_STAFFGUN_L", "Voltaic Staff")):
            self.assertEqual(words.get(key), word, f"the game has renamed {key}")

    def test_a_model_file_is_named_the_way_the_game_names_it(self):
        from nms_save.extras import TOOL_MODELS
        from webapp.common import TOOL_LABELS, tool_type_name
        for kind, filename in TOOL_MODELS.items():
            if kind == "multitool":
                continue            # its name depends on the seed as well; below
            self.assertEqual(tool_type_name(filename), TOOL_LABELS[kind], kind)

    def test_the_rare_three_are_named_from_the_seed(self):
        """A standard tool's description picks the ordinary shape or one of three rare ones, and
        which it picked is read off the generator rather than guessed from the shape."""
        from webapp.common import tool_type_name
        from nms_save.extras import TOOL_MODELS
        f = TOOL_MODELS["multitool"]
        self.assertEqual(tool_type_name(f, "0x11"), "Starter Multi-Tool")
        self.assertEqual(tool_type_name(f, "0x66"), "Experimental Multi-Tool")
        self.assertEqual(tool_type_name(f, "0x33"), "Alien Multi-Tool")
        self.assertEqual(tool_type_name(f, "0xDEADBEEF"), "Pistol Multi-Tool")   # an ordinary one

    def test_a_long_tool_is_a_rifle_and_a_short_one_a_pistol(self):
        """The game names both but never says which it is building, so it is measured."""
        from nms_save.extras import TOOL_MODELS
        from webapp.common import tool_shape, tool_type_name
        f = TOOL_MODELS["multitool"]
        self.assertEqual(tool_shape("multitool", "0x3"), "Rifle")
        self.assertEqual(tool_shape("multitool", "0x1"), "Pistol")
        self.assertEqual(tool_type_name(f, "0x3"), "Rifle Multi-Tool")
        self.assertEqual(tool_type_name(f, "0x1"), "Pistol Multi-Tool")

    def test_nothing_but_the_standard_tool_is_measured_this_way(self):
        """A staff is a staff at any length -- at nearly four units it would otherwise come out
        the longest rifle in the game -- and the rare three are types of their own."""
        from nms_save.extras import TOOL_MODELS
        from webapp.common import tool_shape, tool_type_name
        for kind, filename in TOOL_MODELS.items():
            if kind == "multitool":
                continue
            self.assertIsNone(tool_shape(kind, "0x3"), kind)
            self.assertNotIn("Rifle", tool_type_name(filename, "0x3"), kind)
            self.assertNotIn("Pistol", tool_type_name(filename, "0x3"), kind)
        for seed, word in (("0x11", "Starter"), ("0x66", "Experimental"), ("0x33", "Alien")):
            name = tool_type_name(TOOL_MODELS["multitool"], seed)
            self.assertTrue(name.startswith(word), name)

    def test_the_line_is_drawn_through_a_valley(self):
        """Both shapes really are shapes: the lengths come in two heaps with the line between
        them, and in a sample of a hundred no tool lands anywhere near it."""
        from nms_procgen import generator, model3d
        from webapp.common import RIFLE_LENGTH
        seen = {"Pistol": 0, "Rifle": 0}
        for seed in range(100):
            if "_MULTITOOL_NORMAL" not in [p for _, p in generator.generate(seed, "multitool")]:
                continue
            lo, hi = model3d.ship_model(seed, "multitool")["bounds"]
            length = hi[2] - lo[2]
            self.assertGreater(abs(length - RIFLE_LENGTH), 0.03,
                               f"seed {seed} is {length:.3f} long, right on the line")
            seen["Rifle" if length >= RIFLE_LENGTH else "Pistol"] += 1
        self.assertGreater(seen["Pistol"], 10, "no short tools in a hundred seeds")
        self.assertGreater(seen["Rifle"], 10, "no long tools in a hundred seeds")

    def test_a_tool_with_no_model_at_all_still_gets_a_word(self):
        from webapp.common import tool_type_name
        self.assertTrue(tool_type_name(""))
        self.assertTrue(tool_type_name("MODELS/SOMETHING/NEW.SCENE.MBIN"))


class ACachedModelDoesNotOutliveTheCodeThatMadeIt(unittest.TestCase):
    def test_the_tag_moves_with_the_app_as_well_as_the_game(self):
        """A release that changes what gets drawn has to reach browsers holding yesterday's copy;
        pinning the tag to the game build alone left them waiting for the next game patch."""
        from webapp.routes.designer import _build_tag
        from webapp.version import VERSION
        self.assertIn(VERSION, _build_tag())


class NotEverySeedColoursTheToolItGrew(unittest.TestCase):
    """A model's colours come from the texture lists its materials point at. Half the game's
    multi-tools have no such list on anything, or none that reads from a paint palette, so the
    seed shapes them and leaves them exactly the colour they are."""

    def test_the_ones_with_no_palette_at_all(self):
        from nms_procgen import textures
        for kind in ("swarm_tool", "retro_tool", "grub_cannon", "staff_atlantid",
                     "fishing_rod", "gravity_gun"):
            self.assertEqual(textures.palettes_for(kind), frozenset(), kind)
            self.assertFalse(textures.seed_paints(kind), kind)

    def test_the_ones_that_draw_from_another_palette_than_paint(self):
        """Coloured by the game, but not from the paint palette, so there is no paint to show."""
        from nms_procgen import textures
        for kind, palette in (("atlantid", "Rock"), ("exotic_tool", "Rock"),
                              ("staff_bone", "Custom_Hands"), ("staff_ruin", "SkyNight")):
            self.assertIn(palette, textures.palettes_for(kind), kind)
            self.assertNotIn("Paint", textures.palettes_for(kind), kind)
            self.assertFalse(textures.seed_paints(kind), kind)

    def test_the_ones_the_seed_really_paints(self):
        from nms_procgen import textures
        for kind in ("multitool", "staff", "staff_npc", "switch_tool"):
            self.assertIn("Paint", textures.palettes_for(kind), kind)
            self.assertTrue(textures.seed_paints(kind), kind)

    def test_every_ship_is_still_painted_by_its_seed(self):
        from nms_procgen import textures
        from nms_procgen.generator import ROOTS, TOOLS
        for ship in [k for k in ROOTS if k not in TOOLS]:
            self.assertTrue(textures.seed_paints(ship), ship)

    def test_the_sentinel_tool_wears_the_sentinel_ship_material(self):
        """Why that one is an exception rather than a reading of its data: its body binds the
        same three maps the interceptor's hull does, and that list's BASE layer is Paint, so the
        data alone would colour it. The overlay the list also carries is what buries it."""
        from nms_procgen import textures
        tool = {m for s in textures.ship_materials(0xDEADBEEF, "sentinel_tool")
                for m in textures.material_lists(s)}
        ship = {m for s in textures.ship_materials(0xDEADBEEF, "sentinel")
                for m in textures.material_lists(s)}
        self.assertIn("TEXTURES/COMMON/ROBOTS/SENTINELPROC.TEXTURE.MBIN", tool & ship)
        layers = {l["name"]: l for l in textures.texture_list("TEXTURES/COMMON/ROBOTS/SENTINELPROC.TEXTURE.MBIN")}
        self.assertEqual([o["palette"] for o in layers["BASE"]["options"]], [textures.PAINT])
        uses = {o["name"]: o["use"] for o in layers["OVERLAY"]["options"]}
        self.assertEqual(uses.get("POLICE"), 1, "the overlay left for a sentinel that is not a ship")
        self.assertEqual({uses[k] for k in uses if k != "POLICE"}, {textures.USE_SENTINEL})
        self.assertIn("sentinel_tool", textures.UNPAINTED_IN_GAME)
        self.assertFalse(textures.seed_paints("sentinel_tool"))

    def test_the_preview_sends_colours_only_where_there_are_some(self):
        import json
        import struct
        import webapp.app
        client = webapp.app.app.test_client()

        def head(kind):
            data = client.get("/api/model?ship=%s&seed=0xDEADBEEF" % kind).data
            return json.loads(data[4:4 + struct.unpack_from("<I", data)[0]])
        for kind in ("atlantid", "exotic_tool", "grub_cannon", "sentinel_tool", "staff_bone"):
            self.assertEqual(head(kind)["colours"], {}, f"{kind} was painted a colour of ours")
        for kind in ("multitool", "staff"):
            self.assertTrue(head(kind)["colours"].get("paint"), kind)


class AGameItCannotReadStaysOutOfTheWindow(unittest.TestCase):
    """Reported by a player on 1.9.1 whose game had been updated past it: a notice about pg_off
    at startup, no ships in the list, and opening Design & Find threw crash boxes. The reading
    of the game's code is fixed on this branch, but what turned that into crash boxes was not:
    a warm-up with nothing watching it, and a worker pool that would start anyway and let each
    worker die on its own."""

    def test_no_workers_are_started_when_the_game_code_cannot_be_read(self):
        import multiprocessing
        from unittest import mock
        from nms_procgen import exeaddr, systemgen
        started = []
        with mock.patch.object(exeaddr, "resolve", side_effect=exeaddr.AddressError("pretend")),              mock.patch.object(multiprocessing, "get_context", side_effect=lambda *a: started.append(a)):
            with self.assertRaises(exeaddr.AddressError):
                systemgen.warm_up(1)
        self.assertEqual(started, [], "a worker pool was started for a game that cannot be read")

    def test_the_warm_up_never_throws_out_of_its_thread(self):
        """The two threads this endpoint starts were the only ones in the app with no handler."""
        import threading
        import time
        from unittest import mock
        import webapp.app
        from webapp.routes import find
        loose = []
        before = threading.excepthook
        threading.excepthook = lambda args: loose.append(args.exc_type)
        try:
            with mock.patch.object(find.systemgen, "warm_up", side_effect=RuntimeError("pretend")),                  mock.patch.object(find.fastsearch, "warm_up", side_effect=RuntimeError("pretend")):
                r = webapp.app.app.test_client().post("/api/find/warm", json={})
                self.assertEqual(r.status_code, 200)
                for _ in range(50):          # the threads are daemons; give them their moment
                    if not any(t.name.startswith("Thread") and t.is_alive() for t in threading.enumerate()):
                        break
                    time.sleep(0.02)
        finally:
            threading.excepthook = before
        self.assertEqual(loose, [], "a warm-up threw out of its thread")


class AToolIsColouredByItsSeed(unittest.TestCase):
    """The game has no way to repaint a multi-tool -- its customisation table has a palette for
    the player, the ships, the vehicles, the freighter, the pet and the skiff, and no entry for
    a tool at all. So asking for a colour means looking for a seed that has it, and what the
    search needs is the colour the tool is actually drawn in."""

    def test_the_body_colour_is_the_fourth_of_the_paint_palette(self):
        """A tool's trim material reads Paint/Unique, and Unique resolves to the palette's
        fourth colour. On a ship that colour goes on decals, which is why nothing searched for
        it before; on a tool it is almost the whole thing."""
        from nms_procgen import textures
        for seed in ("0xDEADBEEF", "0x1", "0xCAFEBABE"):
            body = next(t["rgb"] for t in textures.ship_look(seed, "multitool")["textures"]
                        if t["alt"] == "Unique" and t["rgb"])
            index = textures.look_keys(seed)["body"]
            swatch = [round(float(c), 4) for c in textures.palettes()[textures.PAINT][0][index][:3]]
            self.assertEqual(swatch, body, f"{seed}: the body index does not name the body colour")

    def test_a_search_for_a_body_colour_returns_tools_wearing_it(self):
        from nms_procgen import textures
        from nms_procgen.fastsearch import fast_search
        want = 39
        found = [seed for seed, _ in fast_search("multitool", (), (), 3, time_limit=60,
                                                 look={"body": {want}})]
        self.assertEqual(len(found), 3, "no seeds came back for a colour one seed in 64 has")
        swatch = [round(float(c), 4) for c in textures.palettes()[textures.PAINT][0][want][:3]]
        for seed in found:
            body = next(t["rgb"] for t in textures.ship_look(seed, "multitool")["textures"]
                        if t["alt"] == "Unique" and t["rgb"])
            self.assertEqual(body, swatch, f"{seed:#x} does not wear the colour that was asked for")

    def test_only_the_slots_a_tool_is_drawn_in_are_offered(self):
        """A staff has no body colour of its own: its pole and core read the Autophage palettes,
        and only its head and trinkets take paint. Offering it a body row would paint nothing."""
        from nms_procgen import textures
        self.assertIn("Unique", textures.paint_alts_for("multitool"))
        self.assertNotIn("Unique", textures.paint_alts_for("staff"))
        for alt in textures.paint_alts_for("multitool"):
            self.assertIn(alt, textures.ALT_NAMES[:6], "a slot nobody can pick was offered")

    def test_the_page_is_told_which_rows_to_show(self):
        import webapp.app
        rows = {t["ship"]: t["colours"] for t in
                webapp.app.app.test_client().get("/api/multitool/types").get_json()}
        self.assertEqual(rows["multitool"], ["body", "primary", "secondary"])
        self.assertEqual(rows["staff"], ["primary", "secondary"])
        self.assertEqual(rows["atlantid"], [], "a tool the seed cannot colour was offered colours")

    def test_a_colour_the_palette_does_not_have_is_refused(self):
        from webapp.common import parse_look
        self.assertEqual(parse_look({"body": [39]}), {"body": {39}})
        with self.assertRaises(ValueError):
            parse_look({"body": [64]})


class ThePartsLeftBehindByTheExporter(unittest.TestCase):
    """Some parts are in the scene twice: the part, and the shape node beside it that whoever
    exported the model left behind -- _LS6R_1 next to _LS6R_Shape1. The shape carries the same
    geometry under a name no description mentions, so it went past the check for which parts a
    seed picked and was drawn whatever that seed chose."""

    def names_in(self, ship):
        from nms_procgen import model3d
        from nms_procgen.generator import ROOTS
        root = "MODELS/" + ROOTS[ship][len("models/"):].upper().replace(".DESCRIPTOR.MBIN", ".SCENE.MBIN")
        scene = model3d._parsed(root)
        out = {}

        def walk(n):
            typ, name, _, attrs, kids = n
            if typ == "MESH" and attrs.get("HASH"):
                out.setdefault(name.upper(), []).append(int(attrs["HASH"]))
            for k in kids:
                walk(k)
        walk(scene[1])
        return out

    def test_a_shape_node_is_read_as_the_part_it_belongs_to(self):
        from nms_procgen import model3d
        from nms_procgen.generator import all_parts
        options = {p for ps in all_parts("multitool").values() for p in ps}
        trunc = sorted((o for o in options if len(o) >= model3d._TRUNC_LEN), key=len, reverse=True)
        for node, part in (("_LS6R_SHAPE1", "_LS6R_1"), ("_MAG1CLIP_1SHAPE", "_MAG1CLIP_1"),
                           ("_B4CAP_SHAPE2", "_B4CAP_2"), ("_B2T1R_2XRARESHAPE", "_B2T1R_2XRARE")):
            self.assertIn(part, options, part)
            self.assertEqual(model3d._canon(node, options, trunc), part, node)

    def test_a_name_that_is_nobodys_shape_is_left_alone(self):
        """EngineShape13 on the sail ship is a mesh in its own right, not a part's leftover."""
        from nms_procgen import model3d
        from nms_procgen.generator import all_parts
        options = {p for ps in all_parts("solar").values() for p in ps}
        trunc = sorted((o for o in options if len(o) >= model3d._TRUNC_LEN), key=len, reverse=True)
        self.assertEqual(model3d._canon("ENGINESHAPE13", options, trunc), "ENGINESHAPE13")

    def test_a_tool_does_not_wear_a_part_its_seed_did_not_pick(self):
        from nms_procgen import generator, model3d
        nodes = self.names_in("multitool")
        for seed in (1, 2, 3, 0xDEADBEEF):
            chosen = {pid for _, pid in generator.generate(seed, "multitool")}
            drawn = {h for _, h, *_ in model3d.ship_meshes(seed, "multitool")}
            for node, hashes in nodes.items():
                part = model3d._shape_of(node)
                if part is None or part not in {p for g in generator.all_parts("multitool").values() for p in g}:
                    continue
                if part in chosen:
                    continue
                for h in hashes:
                    #  the same geometry can be shared by a part that was picked
                    shared = any(other != node and part2 in chosen
                                 for other, hs in nodes.items() if h in hs
                                 for part2 in [model3d._canon(other, {p for g in generator.all_parts("multitool").values() for p in g}, [])])
                    self.assertTrue(shared or h not in drawn,
                                    f"{seed:#x}: {node} was drawn, but {part} was not picked")

    def test_the_tools_that_change_are_only_tools(self):
        """Ships were measured before and after: of 104 renders, the seven that changed were all
        multi-tools. Nothing in the spacecraft carries a leftover shape node that names a part
        the seed can turn off."""
        from nms_procgen import generator, model3d
        from nms_procgen.generator import ROOTS, TOOLS, all_parts
        for ship in [k for k in ROOTS if k not in TOOLS]:
            options = {p for ps in all_parts(ship).values() for p in ps}
            for node in self.names_in(ship):
                part = model3d._shape_of(node)
                if part in options:
                    #  living ship: _backfeet_ALOD0Shape and _TopHat_A2LOD0Shape. They name a
                    #  part, and the part is one the generator always picks, so nothing moves.
                    self.assertIn(ship, ("living",), f"{ship}: {node} names the part {part}")


class ItemsWearTheirOwnPictures(unittest.TestCase):
    """Every row of the game's item tables names the texture the inventory screen draws it with.
    They are 256px DDS in one archive, which a browser will not show, so they are unpacked one
    at a time and turned into PNGs."""

    def test_every_item_the_game_knows_names_an_icon(self):
        from nms_save import items
        cat = items.catalogue()
        self.assertGreater(len(cat), 2000)
        without = [k for k, v in cat.items() if not v.get("icon")]
        self.assertEqual(without[:5], [], "%d items name no icon" % len(without))

    def test_an_icon_comes_back_as_a_png_of_the_asked_size(self):
        import io
        from PIL import Image
        from nms_save import icons
        for item, size in (("FUEL1", 32), ("CASING", 64), ("PROTECT", 128)):
            data = icons.png(item, size)
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", item)
            with Image.open(io.BytesIO(data)) as im:
                self.assertEqual(im.size, (size, size), item)

    def test_a_rolled_upgrade_wears_the_icon_of_what_it_is(self):
        """A procedural id is the base item plus a seed: ^UT_SHIPGUN1#1234 is a Shield upgrade."""
        from nms_save import icons, items
        base = next(k for k, v in items.catalogue().items() if v["type"] == "Technology" and v.get("icon"))
        self.assertEqual(icons.icon_path("^%s#12345" % base), icons.icon_path(base))

    def test_a_size_the_page_was_not_offered_is_refused(self):
        from nms_save import icons
        with self.assertRaises(icons.IconError):
            icons.png("CASING", 57)

    def test_the_route_serves_it_and_says_when_there_is_none(self):
        import webapp.app
        client = webapp.app.app.test_client()
        ok = client.get("/api/icon/CASING.png?size=64")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers["Content-Type"], "image/png")
        again = client.get("/api/icon/CASING.png?size=64",
                           headers={"If-None-Match": ok.headers["ETag"]})
        self.assertEqual(again.status_code, 304, "the browser is being made to fetch it twice")
        self.assertEqual(client.get("/api/icon/NOT_AN_ITEM.png").status_code, 404)


class FolderPicker(unittest.TestCase):
    """What a player actually points the tool at when it cannot find the game itself."""

    def _install(self, where):
        os.makedirs(os.path.join(where, "Binaries"), exist_ok=True)
        os.makedirs(os.path.join(where, "GAMEDATA", "PCBANKS"), exist_ok=True)
        open(os.path.join(where, "Binaries", "NMS.exe"), "wb").close()
        return where

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from nms_save import gamepath
        self.gamepath = gamepath

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_game_pass_copy_is_a_level_down_in_content(self):
        """Game Pass puts the install in Content, so the folder named after the game is not it."""
        root = os.path.join(self.tmp.name, "XboxGames", "No Man's Sky")
        content = self._install(os.path.join(root, "Content"))
        self.assertEqual(content, self.gamepath.nearby_install(root))

    def test_a_custom_game_pass_folder_is_read_from_the_drives_gaming_root(self):
        """Game Pass can install to any folder; the drive's .GamingRoot names which one.

        xbocpc's copy was at H:\\MS programs\\No Man's Sky\\Content, which the fixed XboxGames/Games
        guesses never reach -- but H:\\.GamingRoot points at "MS programs", so reading it finds the
        folder, and from there the install one level down in Content.
        """
        drive = self.tmp.name
        blob = b"RGBX\x01\x00\x00\x00" + "MS programs".encode("utf-16-le") + b"\x00\x00"
        self.assertEqual(os.path.join(drive, "MS programs"),
                         self.gamepath._gaming_root_folder(blob, drive))
        self.assertEqual("", self.gamepath._gaming_root_folder(b"not a marker", drive))
        with open(os.path.join(drive, ".GamingRoot"), "wb") as f:
            f.write(blob)
        self.assertEqual([os.path.join(drive, "MS programs")],
                         list(self.gamepath._gaming_roots([drive])))
        game = self._install(os.path.join(drive, "MS programs", "No Man's Sky", "Content"))
        self.assertEqual(game, self.gamepath.nearby_install(os.path.join(drive, "MS programs")))

    def test_picking_binaries_or_gamedata_still_finds_the_install(self):
        game = self._install(os.path.join(self.tmp.name, "No Man's Sky"))
        for inside in ("Binaries", "GAMEDATA"):
            self.assertEqual(game, self.gamepath.nearby_install(os.path.join(game, inside)), inside)

    def test_picking_the_steam_library_folder_finds_the_game_inside_it(self):
        common = os.path.join(self.tmp.name, "steamapps", "common")
        game = self._install(os.path.join(common, "No Man's Sky"))
        self.assertEqual(game, self.gamepath.nearby_install(common))

    def test_a_folder_with_no_game_anywhere_near_it_is_still_refused(self):
        empty = os.path.join(self.tmp.name, "nothing", "here")
        os.makedirs(empty)
        self.assertEqual("", self.gamepath.nearby_install(empty))
        with self.assertRaises(self.gamepath.GamePathError) as caught:
            self.gamepath.save_dir(empty)
        self.assertIn("GAMEDATA", str(caught.exception))

    def test_a_present_but_unreadable_install_reports_permissions_not_absence(self):
        """The Game Pass copy sits in a folder Windows owns: present, stat-able, but read-denied.

        os.path.exists passes there while open() does not, so detection must probe a real read
        and, when it is blocked, say so -- not the misleading "not found / probably updated".
        """
        game = self._install(os.path.join(self.tmp.name, "XboxGames", "No Man's Sky", "Content"))
        self.assertEqual("ok", self.gamepath.game_access(game))
        original = self.gamepath._can_read
        self.gamepath._can_read = lambda path: False      # stand in for an ACL that denies reads
        try:
            self.assertEqual("denied", self.gamepath.game_access(game))
            self.assertFalse(self.gamepath.looks_like_game(game))
            with self.assertRaises(self.gamepath.GamePathError) as caught:
                self.gamepath.save_dir(os.path.dirname(game))   # points one level out, as a picker does
            message = str(caught.exception)
            self.assertIn("blocking", message)
            self.assertIn("Read", message)
            self.assertNotIn("not a No Man's Sky folder", message)
        finally:
            self.gamepath._can_read = original

    def test_the_game_is_looked_for_on_every_drive_not_just_c(self):
        """Xbox and manual installs land on whatever drive had room."""
        for drive in self.gamepath._drives():
            self.assertTrue(os.path.isdir(drive), drive)
        self.assertIn("C:" + os.sep, self.gamepath._drives())

    def test_data_still_resolves_when_only_the_store_exe_is_locked(self):
        """The Game Pass exe is encrypted and read-locked while the archives beside it are not, so a
        copy can be denied for the exe-driven features (colours, 3D, system) yet fine for reading
        parts out of the paks. require_data must open it even though require (which needs the exe)
        refuses -- that split is what lets a store user build ships and read seeds."""
        game = self._install(os.path.join(self.tmp.name, "XboxGames", "No Man's Sky", "Content"))
        with open(os.path.join(game, "GAMEDATA", "PCBANKS", "NMSARC.test.pak"), "wb") as f:
            f.write(b"pak")
        read, cand = self.gamepath._can_read, self.gamepath._candidates
        self.gamepath._can_read = lambda p: False if p.lower().endswith("nms.exe") else read(p)
        self.gamepath._candidates = lambda: iter([game])
        self.gamepath.find.cache_clear()
        try:
            self.assertEqual("denied", self.gamepath.game_access(game))   # the exe
            self.assertEqual("ok", self.gamepath.data_access(game))       # the paks
            self.assertEqual("", self.gamepath.find())                    # exe-gated: nothing readable
            self.assertEqual(os.path.abspath(game), self.gamepath.find_data())
            self.assertEqual(os.path.abspath(game), self.gamepath.require_data())
            with self.assertRaises(self.gamepath.GamePathError):
                self.gamepath.require()
        finally:
            self.gamepath._can_read, self.gamepath._candidates = read, cand
            self.gamepath.find.cache_clear()


class AStoreCopyKeepsWorkingAfterTheAclReverts(unittest.TestCase):
    """Game Pass denies reads at some later launch, but os.stat still works. A copy of the exe and
    the already-extracted archive files, kept while access was granted, stand in for the install as
    long as the build (the exe's size+date, by stat) has not changed."""

    def _stamp_name(self, dest, patterns):
        import hashlib
        h = hashlib.sha1("|".join(patterns).encode()).hexdigest()[:12]
        return os.path.join(dest, "_stamp_%s.json" % h)

    def setUp(self):
        import hashlib  # noqa: F401 -- used via _stamp_name
        self.tmp = tempfile.TemporaryDirectory()
        from nms_save import gamepath, gamefiles
        self.gamepath, self.gamefiles = gamepath, gamefiles
        self.install = os.path.join(self.tmp.name, "XboxGames", "No Man's Sky", "Content")
        os.makedirs(os.path.join(self.install, "Binaries"))
        os.makedirs(os.path.join(self.install, "GAMEDATA", "PCBANKS"))
        with open(os.path.join(self.install, "Binaries", "NMS.exe"), "wb") as f:
            f.write(b"MZ" + b"\0" * 4000)
        open(os.path.join(self.install, "GAMEDATA", "PCBANKS", "NMSARC.fake.pak"), "wb").close()
        self.cache = os.path.join(self.tmp.name, "cache")
        os.makedirs(self.cache)
        self._cache0, gamefiles.CACHE = gamefiles.CACHE, self.cache
        self._env0 = os.environ.get("NMS_DIR")
        os.environ["NMS_DIR"] = self.install
        gamepath.find.cache_clear()
        gamefiles.forget()

    def tearDown(self):
        self.gamefiles.CACHE = self._cache0
        if self._env0 is None:
            os.environ.pop("NMS_DIR", None)
        else:
            os.environ["NMS_DIR"] = self._env0
        self.gamepath.find.cache_clear()
        self.gamefiles.forget()
        self.tmp.cleanup()

    def _deny(self):
        self.gamepath._can_read = lambda path: False
        self.gamepath.find.cache_clear()
        self.gamefiles.forget()

    def test_the_cache_stands_in_while_reads_are_denied_then_stops_when_the_build_moves(self):
        gp, gf = self.gamepath, self.gamefiles
        self.assertTrue(gp.is_store_copy(gp.find()))
        self.assertEqual(gf.cached_exe(), gf.mirror_exe())   # mirror the exe while readable
        self.assertTrue(gf.mirror_ok())
        # Stand in for a prior successful extraction: a dest with a stamped file in it.
        dest = os.path.join(self.cache, "tables")
        os.makedirs(dest)
        patterns = ["*fake*"]
        open(os.path.join(dest, "fake.table"), "wb").close()
        with open(self._stamp_name(dest, patterns), "w") as f:
            json.dump({"stamp": "x", "files": ["fake.table"], "missing": []}, f)

        original = gp._can_read
        try:
            self._deny()
            self.assertRaises(gp.GamePathError, gf.banks)        # the install is now unreadable
            self.assertEqual(dest, gf.extract(dest, patterns, "NMSARC.fake.pak"))  # served from cache
            # A game update (the exe's date moves) retires the cache -- it may no longer fit.
            gf.forget()
            st = os.stat(os.path.join(self.install, "Binaries", "NMS.exe"))
            os.utime(os.path.join(self.install, "Binaries", "NMS.exe"), (st.st_mtime + 500, st.st_mtime + 500))
            self.assertFalse(gf.mirror_ok())
            self.assertRaises(gp.GamePathError, lambda: gf.extract(dest, patterns, "NMSARC.fake.pak"))
        finally:
            gp._can_read = original

    def test_every_exe_reader_gets_the_live_exe_while_it_reads_and_the_mirror_when_it_does_not(self):
        """One resolver feeds colours/textures/3D (exe_meta), system gen (exeaddr, emu): live when it
        reads, the kept copy when the ACL blocks it, and a clear error once the build has moved."""
        gp, gf = self.gamepath, self.gamefiles
        live = os.path.join(self.install, "Binaries", "NMS.exe")
        self.assertEqual(live, gf.readable_exe())            # readable: the live exe itself
        original = gp._can_read
        try:
            self._deny()
            self.assertEqual(gf.cached_exe(), gf.readable_exe())   # locked: the mirror that still fits
            st = os.stat(live)
            os.utime(live, (st.st_mtime + 500, st.st_mtime + 500))  # a game update moved the build
            self.assertFalse(gf.mirror_ok())
            with self.assertRaises(gp.GamePathError) as caught:
                gf.readable_exe()
            self.assertIn("blocking", str(caught.exception))
        finally:
            gp._can_read = original

    def test_a_locked_exe_falls_back_to_the_stored_layouts(self):
        """With no readable exe and no mirror, the reflection reader uses the layouts stored with the
        tool. The files it then reads are still checked against those layouts by GUID."""
        from nms_save import gamemeta
        gp, gf = self.gamepath, self.gamefiles
        for name in os.listdir(gf.CACHE):
            os.remove(os.path.join(gf.CACHE, name))         # no mirror kept
        original = gp._can_read
        try:
            self._deny()
            gamemeta.exe_meta.cache_clear()
            meta = gamemeta.exe_meta()
            self.assertIsInstance(meta, gamemeta.TableMeta)
            tl = meta.layout("cTkProceduralTextureList")
            self.assertEqual(0x2548C70C5DE57F08, tl.guid)
            self.assertEqual("cTkProceduralTextureLayer", meta.element(tl, "Layers").name)
        finally:
            gp._can_read = original
            gamemeta.exe_meta.cache_clear()

    def test_a_file_written_for_another_layout_is_refused(self):
        """Offsets from one layout must never be applied to bytes written for another."""
        import struct
        from nms_save import gamemeta
        tl = gamemeta.table_meta().layout("cTkProceduralTextureList")
        header = lambda guid: b"\0" * 0x0C + struct.pack("<IQ", tl.name_hash & 0xFFFFFFFF, guid) + b"\0" * 0x10
        gamemeta.check(tl, header(tl.guid), "right.texture.mbin")            # same layout: accepted
        with self.assertRaises(gamemeta.LayoutMismatch) as caught:
            gamemeta.check(tl, header(tl.guid ^ 1), "changed.texture.mbin")  # another layout: refused
        self.assertIn("changed.texture.mbin", str(caught.exception))
        self.assertIn("probably updated", str(caught.exception))


class StoredLayoutsAgreeWithTheExe(unittest.TestCase):
    """The layouts shipped in nms_save/layouts.json must be exactly the exe's. Skipped where the
    game is not installed, since there is then no exe to compare against."""

    def test_every_stored_class_matches_the_live_exe(self):
        from nms_save import gamemeta, gamepath
        folder = gamepath.find()
        if not folder:
            self.skipTest("no readable No Man's Sky install to compare against")
        live = gamemeta.ExeMeta(os.path.join(folder, "Binaries", "NMS.exe"))
        stored = gamemeta.table_meta()
        for name, s in stored._classes.items():
            e = live.layout(name)
            self.assertEqual((e.name_hash, e.guid, e.size), (s.name_hash, s.guid, s.size), name)
            for f, info in e.fields.items():
                got = s.fields[f]
                self.assertEqual((info["offset"], info["size"], info["count"], info["type"]),
                                 (got["offset"], got["size"], got["count"], got["type"]), f"{name}.{f}")


class ShippedItemsAgreeWithTheGame(unittest.TestCase):
    """The item copy in nms_save/items_table.json must be exactly what the installed game gives, and
    must come from its build. Skipped where the game's files cannot be read to compare against."""

    def test_the_shipped_items_are_the_games_items(self):
        from nms_save import gamepath, items
        try:
            live = items.read_game_catalogue()
        except gamepath.GamePathError as e:
            self.skipTest(f"no readable game files to compare against ({e})")
        shipped = items.shipped_table()
        self.assertIsNotNone(shipped, "nms_save/items_table.json is missing or unreadable")
        self.assertEqual(shipped["items"], live)

    def test_the_shipped_items_are_from_the_installed_build(self):
        from nms_save import gamepath, items
        try:
            now = items.exe_stamp()
        except gamepath.GamePathError as e:
            self.skipTest(f"no readable exe to compare against ({e})")
        self.assertEqual(items.shipped_table()["exe_build"], now,
                         "the game was updated: rebuild with items.write_shipped_table()")


class ARefreshReadsTheGameAgain(unittest.TestCase):
    """"Re-read game files" throws the extracted copies away. The next read has to extract them
    again, not remember the old extraction and report the item tables missing. Runs against a
    temporary cache, so the real one is never touched."""

    def setUp(self):
        from nms_save import gamefiles, gameversion
        self.cache = tempfile.mkdtemp(prefix="refresh_cache_")
        self.saved = gameversion.CACHE, gamefiles.CACHE
        gameversion.CACHE = gamefiles.CACHE = self.cache
        gamefiles.forget()

    def tearDown(self):
        from nms_save import gamefiles, gameversion
        gameversion.CACHE, gamefiles.CACHE = self.saved
        gamefiles.forget()
        shutil.rmtree(self.cache, ignore_errors=True)

    def test_the_item_tables_are_found_after_a_refresh(self):
        from nms_save import gamepath, gameversion, items
        try:
            before = items.read_game_catalogue()
        except gamepath.GamePathError as e:
            self.skipTest(f"no readable game files ({e})")
        gameversion.refresh(everything=True)
        self.assertEqual(len(items.read_game_catalogue()), len(before))


class ItemsWhenTheArchivesAreLocked(unittest.TestCase):
    """A Game Pass copy can deny reads of the game's archives. Names, types and stack sizes then come
    from the copy shipped with the tool, so the inventory still works. Pictures come from their own shipped copy."""

    def setUp(self):
        from nms_save import gamefiles, gamepath, icons, items
        self.gamefiles, self.icons, self.items = gamefiles, icons, items
        self.saved = (gamefiles.banks, items.read_game_catalogue, items.TABLE_FILE, icons.CACHE)

        def locked(*_args, **_kwargs):
            raise gamepath.GamePathError("the game's archives are locked (test)")
        gamefiles.banks = locked
        items.read_game_catalogue = locked
        self.tmp = tempfile.TemporaryDirectory()
        icons.CACHE = self.tmp.name
        items.catalogue.cache_clear()
        items.shipped_table.cache_clear()

    def tearDown(self):
        g, i, ic = self.gamefiles, self.items, self.icons
        g.banks, i.read_game_catalogue, i.TABLE_FILE, ic.CACHE = self.saved
        i.catalogue.cache_clear()
        i.shipped_table.cache_clear()
        self.tmp.cleanup()

    def test_names_and_types_come_from_the_shipped_copy(self):
        shipped = self.items.shipped_table()
        self.assertIsNotNone(shipped)
        self.assertEqual(self.items.item("^FUEL1"), shipped["items"]["FUEL1"])
        self.assertEqual(shipped["items"]["FUEL1"]["type"], "Substance")

    def test_the_inventory_can_add_a_new_item(self):
        save = {"BaseContext": {"PlayerStateData": {"Inventory": {
            "Width": 2, "Height": 1, "Class": {"InventoryClass": "C"},
            "ValidSlotIndices": [{"X": 0, "Y": 0}, {"X": 1, "Y": 0}], "Slots": []}}}}
        inv = self.items.edit_inventory(save, "Inventory", "set", x=1, y=0, id="^FUEL1", amount=50)
        slot = next(s for s in inv["slots"] if (s["x"], s["y"]) == (1, 0))
        self.assertEqual((slot["id"], slot["type"], slot["amount"]), ("^FUEL1", "Substance", 50))
        self.assertEqual(slot["name"], self.items.shipped_table()["items"]["FUEL1"]["name"])

    def test_search_finds_items_by_id(self):
        self.assertIn("FUEL1", [it["id"] for it in self.items.search_items("fuel1")])

    def test_a_locked_install_gets_the_shipped_picture(self):
        import io
        from PIL import Image
        for size in (64, 128):
            data = self.icons.png("^FUEL1", size)
            self.assertEqual(Image.open(io.BytesIO(data)).size, (size, size))

    def test_a_picture_the_tool_does_not_carry_is_an_icon_error(self):
        from unittest import mock
        with mock.patch.object(self.icons, "icon_path", return_value="TEXTURES/UI/NOT/SHIPPED.DDS"):
            with self.assertRaises(self.icons.IconError):
                self.icons.png("^FUEL1", 64)

    def test_without_the_shipped_copy_the_game_error_still_comes_back(self):
        from nms_save import gamepath
        self.items.TABLE_FILE = os.path.join(self.tmp.name, "missing.json")
        self.items.shipped_table.cache_clear()
        self.items.catalogue.cache_clear()
        with self.assertRaises(gamepath.GamePathError):
            self.items.catalogue()


def _inv_grid(w, h, valid, cls="C"):
    """An inventory like the save's, with the first `valid` cells of the grid unlocked."""
    return {"Width": w, "Height": h, "Class": {"InventoryClass": cls},
            "ValidSlotIndices": [{"X": i % w, "Y": i // w} for i in range(valid)], "Slots": []}


def _ship_entry(filename, cls):
    return {"Resource": {"Filename": filename}, "Inventory": _inv_grid(7, 18, 0, cls),
            "Inventory_TechOnly": _inv_grid(7, 9, 0, cls), "Inventory_Cargo": _inv_grid(7, 5, 0, cls)}


class ExosuitAndCargoLimits(unittest.TestCase):
    """Expand and the slot count stop at the limit the game's own tables give. The Exosuit's come from
    the game's personal inventory balance, and the game gives cargo no slots at all."""

    @classmethod
    def setUpClass(cls):
        from nms_save import items
        cls.items = items

    def save(self, player=None):
        ps = {"Inventory": _inv_grid(10, 12, 24), "Inventory_TechOnly": _inv_grid(7, 3, 10),
              "Inventory_Cargo": _inv_grid(7, 5, 0), "FishPlatformInventory": _inv_grid(6, 10, 0),
              "ShipOwnership": [_ship_entry("MODELS/COMMON/SPACECRAFT/SENTINELSHIP/SENTINELSHIP_PROC.SCENE.MBIN", "S")]}
        ps.update(player or {})
        return {"BaseContext": {"PlayerStateData": ps}}

    def expand(self, path, player=None):
        return self.items.edit_inventory(self.save(player), path, "expand")

    def test_the_exosuit_expands_to_the_game_limit(self):
        inv = self.expand("Inventory")
        self.assertEqual((inv["max_slots"], len(inv["valid"])), (48, 48))

    def test_the_exosuit_technology_expands_to_its_limit(self):
        inv = self.expand("Inventory_TechOnly")
        self.assertEqual((inv["max_slots"], len(inv["valid"])), (50, 50))

    def test_a_survival_save_has_the_smaller_technology_limit(self):
        survival = {"DifficultyState": {"Preset": {"DifficultyPresetType": "Survival"}}}
        self.assertEqual(len(self.expand("Inventory_TechOnly", survival)["valid"]), 14)

    def test_a_custom_preset_uses_the_normal_limit(self):
        custom = {"DifficultyState": {"Preset": {"DifficultyPresetType": "Custom"}}}
        self.assertEqual(len(self.expand("Inventory_TechOnly", custom)["valid"]), 50)

    def test_the_slot_count_cannot_pass_the_limit(self):
        with self.assertRaises(self.items.InventoryError):
            self.items.edit_inventory(self.save(), "Inventory", "slots", count=49)
        inv = self.items.edit_inventory(self.save(), "Inventory", "slots", count=48)
        self.assertEqual(len(inv["valid"]), 48)

    def test_an_unlock_past_the_limit_is_refused(self):
        full = {"Inventory": _inv_grid(10, 12, 48)}
        with self.assertRaises(self.items.InventoryError):
            self.items.edit_inventory(self.save(full), "Inventory", "unlock", x=0, y=5)

    def test_cargo_takes_no_slots(self):
        inv = self.expand("Inventory_Cargo")
        self.assertEqual((inv["max_slots"], len(inv["valid"])), (0, 0))
        with self.assertRaises(self.items.InventoryError):
            self.items.edit_inventory(self.save(), "Inventory_Cargo", "unlock", x=0, y=0)

    def test_a_ship_takes_its_class_limit_and_no_cargo(self):
        self.assertEqual(len(self.expand("ShipOwnership.0.Inventory")["valid"]), 120)  # S-class general
        self.assertEqual(len(self.expand("ShipOwnership.0.Inventory_TechOnly")["valid"]), 60)  # S-class tech
        self.assertEqual(len(self.expand("ShipOwnership.0.Inventory_Cargo")["valid"]), 0)

    def test_a_storage_the_tables_do_not_cover_expands_to_its_grid(self):
        inv = self.expand("FishPlatformInventory")
        self.assertEqual((inv["max_slots"], len(inv["valid"])), (None, 60))

    def test_a_user_mistake_is_not_a_game_error(self):
        self.assertTrue(issubclass(self.items.InventoryError, ValueError))
        self.assertFalse(issubclass(self.items.InventoryError, self.items.ItemError))

    def test_locked_archives_use_the_shipped_copy(self):
        from nms_save import gamepath
        real = self.items.inventory_caps

        def locked():
            raise gamepath.GamePathError("the game's archives are locked (test)")
        self.items.inventory_caps = locked
        try:
            self.assertEqual(self.items.slot_limits(), self.items.shipped_limits())
            self.assertEqual(len(self.expand("Inventory")["valid"]), 48)
        finally:
            self.items.inventory_caps = real

    def test_a_changed_table_is_reported_not_covered_by_the_shipped_copy(self):
        from nms_save import gamemeta
        real = self.items.inventory_caps

        def changed():
            raise gamemeta.LayoutMismatch("the inventory table changed (test)")
        self.items.inventory_caps = changed
        try:
            with self.assertRaises(gamemeta.LayoutMismatch):
                self.items.slot_limits()
        finally:
            self.items.inventory_caps = real

    def test_a_view_opens_without_limits_and_an_edit_still_refuses(self):
        from nms_save import gamepath
        real = self.items.slot_limits

        def unreadable():
            raise gamepath.GamePathError("no limits (test)")
        self.items.slot_limits = unreadable
        try:
            self.assertIsNone(self.items.get_inventory(self.save(), "Inventory")["max_slots"])
            with self.assertRaises(gamepath.GamePathError):
                self.items.edit_inventory(self.save(), "Inventory", "expand")
        finally:
            self.items.slot_limits = real

    def test_the_shipped_limits_agree_with_the_game(self):
        from nms_save import gamepath
        try:
            live = self.items.inventory_caps()
        except gamepath.GamePathError:
            self.skipTest("the game's archives are not readable here")
        shipped = self.items.shipped_limits()
        self.assertIsNotNone(shipped)
        self.assertEqual(shipped["ship"], {k: {kind: tuple(v) for kind, v in rows.items()}
                                           for k, rows in live["ship"].items()})
        self.assertEqual(shipped["weapon"], tuple(live["weapon"]))
        self.assertEqual(shipped["player"], live["player"])

    def test_the_health_page_says_where_the_layouts_came_from(self):
        from nms_save import gamemeta
        from webapp.routes import health
        real = gamemeta.exe_meta
        try:
            if isinstance(real(), gamemeta.ExeMeta):
                self.assertIn("read from NMS.exe", health._layouts_note())
            gamemeta.exe_meta = lambda: gamemeta.table_meta()
            self.assertIn("from the stored copy", health._layouts_note())
        finally:
            gamemeta.exe_meta = real


class GameTablesWhenTheArchivesAreLocked(unittest.TestCase):
    """The tables read from the game's archives (quest text, the shop, recipes, the corvette build
    menu, the multi-tool choices) come from the copy shipped with the tool while the archives are
    locked. A broken read is shown, not covered by that copy."""

    @staticmethod
    def _locked(*_args, **_kwargs):
        from nms_save import gamepath
        raise gamepath.GamePathError("the game's archives are locked (test)")

    def test_the_shipped_tables_are_the_games_own(self):
        import json
        from nms_save import extras, gamepath, quests, shipped
        from nms_procgen import corvette_parts, generator
        try:
            missions = quests._read_missions()
            strings = quests._read_strings()
            catalogue = corvette_parts._read_catalogue()
            live = {"shop": extras._read_shop_specials(), "recipes": extras._read_recipes(),
                    "word_groups": extras._read_word_groups(), "quest_missions": missions,
                    "corvette_catalogue": catalogue, "corvette_parts": corvette_parts._read_parts()}
        except gamepath.GamePathError:
            self.skipTest("the game's archives are not readable here")
        self.assertEqual(shipped.section("shop"), live["shop"])
        self.assertEqual(shipped.section("recipes"), live["recipes"])
        self.assertEqual(shipped.section("word_groups"), live["word_groups"])
        self.assertEqual(shipped.section("quest_missions"), json.loads(json.dumps(missions)))
        self.assertEqual(shipped.section("corvette_catalogue"), catalogue)
        self.assertEqual({pid: {style: path for style, path in pairs}
                          for pid, pairs in shipped.section("corvette_parts").items()},
                         live["corvette_parts"])
        quest_text = shipped.section("quest_text")
        self.assertTrue(quest_text and all(strings[k] == v for k, v in quest_text.items()))
        self.assertEqual(set(shipped.section("corvette_drawable")),
                         {m for m in catalogue if corvette_parts._drawable_live(m)})
        for kind in generator.TOOLS:
            self.assertEqual(shipped.section("multitool_types")[kind], shipped._tool_facts(kind), kind)

    def test_the_shipped_tables_are_from_the_installed_build(self):
        from nms_save import gamepath, items, shipped
        try:
            stamp = items.exe_stamp()
        except gamepath.GamePathError:
            self.skipTest("the game's exe is not readable here")
        self.assertEqual(shipped.section("exe_build"), stamp,
                         "the game changed since game_tables.json was made: rebuild it with shipped.write()")

    def test_locked_archives_use_the_shipped_tables(self):
        from unittest import mock
        from nms_save import extras, quests, shipped
        from nms_procgen import corvette_parts
        public = [
            (extras, "shop_specials", "_read_shop_specials"),
            (extras, "recipes", "_read_recipes"),
            (extras, "word_groups", "_read_word_groups"),
            (quests, "missions", "_read_missions"),
            (quests, "strings", "_read_strings"),
            (corvette_parts, "catalogue", "_read_catalogue"),
            (corvette_parts, "parts", "_read_parts"),
        ]
        for mod, public_name, live_name in public:
            fn = getattr(mod, public_name)
            fn.cache_clear()
            try:
                with mock.patch.object(mod, live_name, side_effect=self._locked):
                    got = fn()
            finally:
                fn.cache_clear()
            self.assertTrue(got, public_name)
        with mock.patch.object(quests, "_read_missions", side_effect=self._locked):
            quests.missions.cache_clear()
            try:
                self.assertIn("ACT1_STEP1", quests.missions())
            finally:
                quests.missions.cache_clear()
        with mock.patch.object(corvette_parts, "_read_parts", side_effect=self._locked):
            corvette_parts.parts.cache_clear()
            try:
                styles = {s for models in corvette_parts.parts().values() for s in models}
                self.assertTrue(styles and all(isinstance(s, int) for s in styles))
            finally:
                corvette_parts.parts.cache_clear()
        drawable = shipped.section("corvette_drawable")
        with mock.patch.object(corvette_parts, "_drawable_live", side_effect=self._locked):
            corvette_parts.drawable.cache_clear()
            try:
                self.assertTrue(corvette_parts.drawable("^" + drawable[0]))
                self.assertFalse(corvette_parts.drawable("NOT_A_REAL_MODULE"))
            finally:
                corvette_parts.drawable.cache_clear()

    def test_locked_archives_give_the_shipped_multitool_choices(self):
        from unittest import mock
        from nms_save import shipped
        from nms_procgen import textures
        from webapp.routes import designer
        copy = shipped.section("multitool_types")
        with mock.patch.object(textures, "seed_paints", side_effect=self._locked), \
                mock.patch.object(designer, "choices_in", side_effect=self._locked):
            for kind in designer.TOOL_CHOICES:
                choices, painted, alts = designer._tool_facts(kind)
                self.assertEqual((choices, painted, sorted(alts)),
                                 (copy[kind]["choices"], copy[kind]["painted"], copy[kind]["alts"]), kind)

    def test_a_missing_copy_shows_the_locked_error(self):
        from unittest import mock
        from nms_save import extras, gamepath, shipped
        extras.shop_specials.cache_clear()
        try:
            with mock.patch.object(extras, "_read_shop_specials", side_effect=self._locked), \
                    mock.patch.object(shipped, "section", return_value=None):
                with self.assertRaises(gamepath.GamePathError):
                    extras.shop_specials()
        finally:
            extras.shop_specials.cache_clear()

    def test_a_broken_read_is_shown_not_covered_by_the_copy(self):
        from unittest import mock
        from nms_save import extras, gamefiles
        broken = gamefiles.GameFileError("the game archives could not be read to the end (test)")
        extras.recipes.cache_clear()
        try:
            with mock.patch.object(extras, "_read_recipes", side_effect=broken):
                with self.assertRaises(gamefiles.GameFileError):
                    extras.recipes()
        finally:
            extras.recipes.cache_clear()


class ShippedPicturesAgreeWithTheGame(unittest.TestCase):
    """The pictures shipped for locked installs are the game's own, from the installed build."""

    def setUp(self):
        from nms_save import gamepath, icons, items
        self.icons, self.items = icons, items
        try:
            catalogue = items.read_game_catalogue()
        except gamepath.GamePathError as e:
            self.skipTest(f"game files not available: {e}")
        self.textures = sorted({str(row["icon"]).lower().lstrip("/")
                                for row in catalogue.values() if row.get("icon")})

    def test_every_texture_the_game_names_has_a_shipped_picture(self):
        import zipfile
        with zipfile.ZipFile(self.icons.SHIPPED_PICTURES) as z:
            names = set(z.namelist()) - {"manifest.json"}
        self.assertEqual(names, set(self.textures),
                         "rebuild with icons.write_shipped_pictures() after a game update")

    def test_the_shipped_pictures_are_from_the_installed_build(self):
        import json
        import zipfile
        from nms_save import gamepath
        try:
            stamp = self.items.exe_stamp()
        except (gamepath.GamePathError, OSError) as e:
            self.skipTest(f"game executable not readable: {e}")
        with zipfile.ZipFile(self.icons.SHIPPED_PICTURES) as z:
            manifest = json.loads(z.read("manifest.json"))
        self.assertEqual(manifest["exe_build"], stamp,
                         "the game was updated: rebuild with icons.write_shipped_pictures()")

    def test_sample_pictures_match_what_the_game_gives(self):
        import io
        import zipfile
        from PIL import Image
        with zipfile.ZipFile(self.icons.SHIPPED_PICTURES) as z:
            for texture in self.textures[::200]:
                shipped = Image.open(io.BytesIO(z.read(texture))).convert("RGBA")
                game = Image.open(io.BytesIO(
                    self.icons._as_png(self.icons._from_pak(texture), self.icons.SHIPPED_SIZE)))
                self.assertEqual(shipped.tobytes(), game.convert("RGBA").tobytes(), texture)


class GamePassSaves(unittest.TestCase):
    """The Xbox / Game Pass WGS container store, built to spec and driven end to end.

    There is no real Game Pass install on the build machine, so this stands up a synthetic wgs
    tree whose containers.index and container.N bytes follow the documented format exactly, then
    runs the tool's own open/edit/write/backup/restore over it. It proves the format logic and
    the storage seam; it cannot prove the bytes match a real console-written save.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "cache")
        self.local = os.path.join(self.tmp.name, "local")
        os.makedirs(self.cache)
        os.environ["NMS_TOOL_CACHE"] = self.cache
        os.environ["LOCALAPPDATA"] = self.local
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen", "webapp"))]:
            del sys.modules[mod]
        from nms_save import codec, save, wgs, locator
        self.codec, self.save, self.wgs, self.locator = codec, save, wgs, locator

    def tearDown(self):
        self.tmp.cleanup()

    # -- builders that emit the exact on-disk bytes -----------------------------

    def _wstr(self, text):
        return struct.pack("<i", len(text)) + text.encode("utf-16-le")

    def _index(self, entries):
        import uuid
        out = bytearray()
        out += struct.pack("<I", 0x0E)                 # type/version
        out += struct.pack("<i", len(entries))         # container count
        out += self._wstr("")                          # package display name (empty on PC)
        out += self._wstr("HelloGames.NoMansSky_bs190hzg1sesy!App")
        out += struct.pack("<Q", 0x01D9000000000000)   # FILETIME
        out += struct.pack("<I", 0)                    # unknown
        out += self._wstr("index-id")
        out += b"\x00" * 8                             # unknown
        guids = {}
        for name, num, size in entries:
            g = uuid.uuid4()
            guids[name] = g
            out += self._wstr(name)
            out += self._wstr(name)                    # duplicate
            out += self._wstr("0x8000000000000000")    # quoted-hex text
            out += struct.pack("<B", num)
            out += struct.pack("<I", 1)                # save type
            out += g.bytes_le                          # folder GUID
            out += struct.pack("<Q", 0x01D9000000000000)
            out += b"\x00" * 8                         # unknown
            out += struct.pack("<I", size)             # blob size
            out += b"\x00" * 4                         # unknown
        return bytes(out), guids

    def _container(self, name, blob_guid):
        nb = name.encode("utf-16-le")[:128]
        nb = nb + b"\x00" * (128 - len(nb))
        return b"\x04\x00\x00\x00" + struct.pack("<i", 1) + nb + blob_guid.bytes_le + blob_guid.bytes_le

    def _tree(self, saves):
        """saves: {container_name: json_text}. Returns the user dir."""
        import uuid
        user = os.path.join(self.local, "Packages", "HelloGames.NoMansSky_bs190hzg1sesy",
                            "SystemAppData", "wgs", "000000000000ABCD_28551786326CA3F1")
        os.makedirs(user)
        entries = []
        blobs = {}
        for name, text in saves.items():
            raw = self.codec.encode(text, chunked=False)
            blobs[name] = raw
            entries.append((name, 1, len(raw)))
        index, guids = self._index(entries)
        with open(os.path.join(user, "containers.index"), "wb") as f:
            f.write(index)
        for name, text in saves.items():
            folder = os.path.join(user, guids[name].hex.upper())
            os.makedirs(folder)
            blob_guid = uuid.uuid4()
            with open(os.path.join(folder, "container.1"), "wb") as f:
                f.write(self._container(name, blob_guid))
            with open(os.path.join(folder, blob_guid.hex.upper()), "wb") as f:
                f.write(blobs[name])
        return user

    # -- the tests --------------------------------------------------------------

    def test_a_game_pass_save_reads_back_as_itself(self):
        user = self._tree({"save.hg": '{"version":1,"note":"hello"}'})
        handle = self.wgs.make_handle(user, "save.hg")
        self.assertEqual(b'{"version":1,"note":"hello"}', self.wgs.read(handle).rstrip(b"\x00"))
        opened = self.save.open_save(handle)
        self.assertEqual("hello", opened.readable["note"])

    def test_the_locator_lists_it_with_slot_and_kind(self):
        self._tree({"save.hg": '{"a":1}', "save2.hg": '{"a":2}', "mf_save.hg": '{"a":9}'})
        # the build machine has real Steam save.hg files too; keep only the Game Pass ones
        saves = {s.slot_name: s for s in self.locator.find_saves() if self.wgs.is_handle(s.path)}
        self.assertIn("save.hg", saves)
        self.assertIn("save2.hg", saves)
        self.assertNotIn("mf_save.hg", saves)          # manifests are not saves
        self.assertTrue(self.wgs.is_handle(saves["save.hg"].path))
        self.assertEqual(1, saves["save.hg"].slot)
        self.assertEqual("Autosave", saves["save.hg"].kind)
        self.assertEqual("Manual save", saves["save2.hg"].kind)

    def test_newer_xbox_slot_names_are_found(self):
        # Real Game Pass builds name the containers Slot1Auto / Slot1Manual / AccountData, not
        # save.hg -- reproduced from a real containers.index (2026-12-31). AccountData is not a
        # save; the two slot containers are, and map to the same slot/kind as the Steam scheme.
        self._tree({"AccountData": '{"a":0}', "Slot1Auto": '{"a":1}', "Slot1Manual": '{"a":2}'})
        saves = {s.slot_name: s for s in self.locator.find_saves() if self.wgs.is_handle(s.path)}
        self.assertIn("Slot1Auto", saves)
        self.assertIn("Slot1Manual", saves)
        self.assertNotIn("AccountData", saves)
        self.assertEqual(1, saves["Slot1Auto"].slot)
        self.assertEqual("Autosave", saves["Slot1Auto"].kind)
        self.assertEqual(1, saves["Slot1Manual"].slot)
        self.assertEqual("Manual save", saves["Slot1Manual"].kind)
        self.assertEqual(1, self.save.open_save(saves["Slot1Auto"].path).readable["a"])

    def test_writing_bumps_the_generation_and_the_game_still_finds_it(self):
        user = self._tree({"save.hg": '{"version":1,"note":"hello"}'})
        handle = self.wgs.make_handle(user, "save.hg")
        entry = next(e for e in self._entries(user) if e.name == "save.hg")
        folder = os.path.join(user, self.wgs._guid_name(entry.folder))
        old_blob = self.wgs._locate(user, "save.hg")[3]

        opened = self.save.open_save(handle)
        opened.readable["note"] = "edited"
        opened.write()

        entry2 = next(e for e in self._entries(user) if e.name == "save.hg")
        self.assertEqual(2, entry2.num, "the index must point at the new generation")
        self.assertTrue(os.path.exists(os.path.join(folder, "container.2")))
        self.assertFalse(os.path.exists(os.path.join(folder, "container.1")), "old generation cleaned")
        self.assertFalse(os.path.exists(old_blob), "old blob cleaned")
        self.assertEqual("edited", self.save.open_save(handle).readable["note"])

    def test_only_three_fields_of_the_index_change_on_write(self):
        """Everything but the one entry's generation, size and timestamp must be byte-identical."""
        user = self._tree({"save.hg": '{"n":"a"}'})
        with open(os.path.join(user, "containers.index"), "rb") as _f:
            before = _f.read()
        entry = next(e for e in self._entries(user) if e.name == "save.hg")
        handle = self.wgs.make_handle(user, "save.hg")
        opened = self.save.open_save(handle)
        opened.readable["n"] = "bb"
        opened.write()
        with open(os.path.join(user, "containers.index"), "rb") as _f:
            after = _f.read()
        self.assertEqual(len(before), len(after))
        changed = [i for i in range(len(before)) if before[i] != after[i]]
        allowed = {entry.num_off} | set(range(entry.created_off, entry.created_off + 8)) \
            | set(range(entry.size_off, entry.size_off + 4))
        self.assertTrue(set(changed).issubset(allowed),
                        "write touched index bytes outside the generation/size/timestamp fields")

    def test_backup_and_restore_round_trip_outside_the_game_folder(self):
        user = self._tree({"save.hg": '{"n":"original"}'})
        handle = self.wgs.make_handle(user, "save.hg")
        opened = self.save.open_save(handle)
        opened.readable["n"] = "changed"
        backup = opened.write()
        self.assertTrue(backup and os.path.exists(backup))
        self.assertFalse(backup.startswith(self.local),
                         "backups must not live in the game's wgs folder, where it enumerates saves")
        self.assertIn(self.cache, backup)
        self.assertEqual("changed", self.save.open_save(handle).readable["n"])
        self.save.restore_backup(handle, backup)
        self.assertEqual("original", self.save.open_save(handle).readable["n"])

    def _entries(self, user):
        with open(os.path.join(user, "containers.index"), "rb") as f:
            return self.wgs._parse_index(f.read())


class DeferredImports(unittest.TestCase):
    """Imports written inside a function only run when that function does.

    Nothing -- not start-up, not a test that never calls the route -- notices when the name
    they ask for has been renamed or dropped, so they rot quietly and then take out one
    button in the shipped build. This reads every one of them without running it.
    """
    PACKAGES = ("webapp", "nms_save", "nms_procgen")

    def _names(self):
        import ast
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for pkg in self.PACKAGES:
            for where, _dirs, files in os.walk(os.path.join(root, pkg)):
                for name in files:
                    if not name.endswith(".py"):
                        continue
                    path = os.path.join(where, name)
                    with open(path, encoding="utf-8") as f:
                        tree = ast.parse(f.read(), path)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.ImportFrom) and node.module:
                            if node.module.split(".")[0] in self.PACKAGES:
                                yield os.path.relpath(path, root), node

    def test_every_name_imported_from_our_own_packages_is_really_there(self):
        import importlib
        import importlib.util
        missing = []
        for path, node in self._names():
            try:
                mod = importlib.import_module(node.module)
            except Exception as e:
                missing.append("%s:%d imports %s, which will not import (%s)"
                               % (path, node.lineno, node.module, type(e).__name__))
                continue
            for alias in node.names:
                if alias.name == "*" or hasattr(mod, alias.name):
                    continue
                try:  # a submodule counts, even before anything has imported it
                    if importlib.util.find_spec(mod.__name__ + "." + alias.name):
                        continue
                except (ImportError, AttributeError, ValueError):
                    pass
                missing.append("%s:%d  from %s import %s"
                               % (path, node.lineno, node.module, alias.name))
        self.assertEqual([], missing, "imports that would raise if the code reached them:" +
                         "".join("" + m for m in missing))

    def test_the_folder_picker_and_the_re_read_button_can_drop_the_generator(self):
        """Both went through a name find.py no longer had, so both died on a fresh install."""
        from nms_procgen import systemgen
        self.assertTrue(callable(systemgen.forget))
        systemgen.forget()  # safe with nothing borrowed yet


if __name__ == "__main__":
    unittest.main(verbosity=2)
