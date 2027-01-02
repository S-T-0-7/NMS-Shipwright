"""The stored 3D game files (nms_procgen/filepack), for a locked install.

    python tests/test_filepack.py

The unit tests make a small copy on the spot and need no game. The comparison against the live game
needs a copy built by `python -m nms_procgen.filepack` and an install that can be read, and skips
when either is missing. A locked install is simulated the way the other lock tests do it: reads under
the game folder are denied, no exe mirror stands in, and the bundled and converted caches are hidden.
"""
import hashlib
import io
import json
import lzma
import math
import os
import sys
import tempfile
import types
import unittest
import zipfile
from contextlib import contextmanager
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SHIP_SEED = 0xA547AB958C97E439
COLOUR_FLOOR_DB = 28  # the lowest decoded-RGB agreement a stored colour map may show against its DDS


def _load():
    """Fresh copies of the modules under test, so no earlier test's patches or caches come along."""
    for name in [m for m in sys.modules if m.startswith(("nms_save", "nms_procgen"))]:
        del sys.modules[name]
    from nms_save import gamefiles, gamepath, items
    from nms_procgen import anim, corvette_parts, filepack, mbin, model3d, shiptex, skin, textures
    return types.SimpleNamespace(gamefiles=gamefiles, gamepath=gamepath, items=items, anim=anim,
                                 corvette_parts=corvette_parts, filepack=filepack, mbin=mbin,
                                 model3d=model3d, shiptex=shiptex, skin=skin, textures=textures)


def _clear_caches(m):
    """Drop every cached answer, the archive memo and the open copy, so the next read starts from nothing."""
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith(("nms_save", "nms_procgen")):
            continue
        for value in list(vars(mod).values()):
            if hasattr(value, "cache_clear"):
                value.cache_clear()
            if isinstance(value, type):
                for attr in list(vars(value).values()):
                    if hasattr(attr, "cache_clear"):
                        attr.cache_clear()
    m.gamefiles.forget()
    m.filepack.forget()
    m.model3d._MESHES.clear()


@contextmanager
def _locked(m):
    """Archives and exe both unreadable, no exe mirror, the bundled and converted caches hidden.

    Yields the list of reads that were refused, so a test can show the lock really applied.
    """
    _clear_caches(m)
    denied = []

    def deny(path):
        denied.append(path)
        return False

    with tempfile.TemporaryDirectory() as bundle, tempfile.TemporaryDirectory() as meshes, \
            tempfile.TemporaryDirectory() as dds, \
            mock.patch.object(m.gamepath, "_can_read", deny), \
            mock.patch.object(m.gamefiles, "mirror_ok", lambda: False), \
            mock.patch.object(m.mbin, "_BUNDLED", bundle), \
            mock.patch.object(m.model3d, "MODEL_DIR", meshes), \
            mock.patch.object(m.shiptex, "CACHE", dds):
        try:
            yield denied
        finally:
            _clear_caches(m)


def _copy(m, path, files, absent=(), fmt=None, gamepack=None):
    """Write a stored copy the way build() does. `files` maps (kind, game path) to the game's bytes, and
    the kinds build() keeps as lzma are compressed here. `absent` lists (kind, game path) the game lacks.
    `gamepack` is the part-list JSON the copy carries, if any."""
    index = {"format": m.filepack.FORMAT if fmt is None else fmt, "exe_build": None, "files": {}}
    with zipfile.ZipFile(path, "w") as z:
        for n, ((kind, name), data) in enumerate(files.items()):
            member = f"{n:05d}.bin"
            z.writestr(member, lzma.compress(data) if kind in m.filepack.LZMA_KINDS else data)
            index["files"][m.filepack.key(kind, name)] = member
        for kind, name in absent:
            index["files"][m.filepack.key(kind, name)] = None
        if gamepack is not None:
            index["gamepack"] = "gamepack.bin"
            z.writestr("gamepack.bin", lzma.compress(gamepack))
        z.writestr(m.filepack.INDEX, json.dumps(index))


def _mesh_blob(hashes, positions, codes, uvs, indices, skin=None):
    """One geometry's stored meshes as filepack._mesh_blob packs them: an lzma-compressed npz.
    `skin` is (joint ids, {hash: (blend indices, blend weights)} or None), or None for a rigid part."""
    arrays = {"hashes": np.array(hashes, np.uint64), "skinned": np.array(skin is not None)}
    for i, (p, c, t, ix) in enumerate(zip(positions, codes, uvs, indices)):
        arrays[f"p{i}"], arrays[f"u{i}"], arrays[f"t{i}"], arrays[f"i{i}"] = p, c, t, ix
    if skin is not None:
        ids, blend = skin
        arrays["ids"] = np.array(ids, np.int32)
        arrays["blend"] = np.array(blend is not None)
        if blend is not None:
            bh = list(blend)
            arrays["bhashes"] = np.array(bh, np.uint64)
            for j, h in enumerate(bh):
                arrays[f"b{j}"], arrays[f"w{j}"] = blend[h]
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return lzma.compress(buf.getvalue())


def _model_digest(model):
    h = hashlib.sha1()
    for key in sorted(model["groups"], key=str):
        p, n, uv, ix = model["groups"][key]
        h.update(repr(key).encode())
        for arr in (p, n, uv, ix):
            h.update(arr.tobytes())
    h.update(repr(model["bounds"]).encode())
    h.update(repr(model.get("posable")).encode())
    return h.hexdigest()


def _pose_digest(pose):
    h = hashlib.sha1()
    for name in sorted(pose):
        h.update(name.encode())
        h.update(pose[name].tobytes())
    return h.hexdigest()


def _rgb(data):
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        return np.asarray(im.convert("RGB")).astype(np.float64)


def _psnr(a, b):
    mse = np.mean((a - b) ** 2)
    return 99.0 if mse == 0 else 10 * math.log10(255 * 255 / mse)


class TheStoredFilesStandInOnlyWhenTheArchivesAreLocked(unittest.TestCase):
    def setUp(self):
        self.m = _load()
        self.tmp = tempfile.TemporaryDirectory()
        self.copy = os.path.join(self.tmp.name, "filepack.zip")
        _copy(self.m, self.copy,
              {("scene", "MODELS/A.SCENE.MBIN"): b"scene-a",
               ("material", "MODELS/M.MATERIAL.MBIN"): b"material-m",
               ("tex", "TEXTURES/X.DDS"): b"dds-x"},
              absent=[("scene", "MODELS/NONE.SCENE.MBIN"), ("tex", "TEXTURES/NONE.DDS")])
        self.patch = mock.patch.object(self.m.filepack, "PACK_PATHS", (self.copy,))
        self.patch.start()
        self.m.filepack.forget()

    def tearDown(self):
        self.patch.stop()
        self.m.filepack.forget()
        self.tmp.cleanup()

    def refusing(self):
        def live():
            raise self.m.gamepath.GamePathError("locked (test)")
        return live

    def test_a_live_read_is_used_when_the_archives_can_be_read(self):
        self.assertEqual(self.m.filepack.read("scene", "MODELS/A.SCENE.MBIN", lambda: b"live"), b"live")

    def test_a_lock_takes_the_stored_bytes_whatever_the_case_or_slash_of_the_path(self):
        self.assertEqual(self.m.filepack.read("scene", "models\\a.scene.mbin", self.refusing()), b"scene-a")

    def test_a_stored_absence_is_none(self):
        self.assertIsNone(self.m.filepack.read("scene", "MODELS/NONE.SCENE.MBIN", self.refusing()))

    def test_a_file_the_copy_never_took_is_an_error_not_a_quiet_miss(self):
        with self.assertRaises(self.m.gamepath.GamePathError):
            self.m.filepack.read("scene", "MODELS/OTHER.SCENE.MBIN", self.refusing())

    def test_with_no_copy_the_lock_is_reported(self):
        missing = os.path.join(self.tmp.name, "none.zip")
        with mock.patch.object(self.m.filepack, "PACK_PATHS", (missing,)):
            self.m.filepack.forget()
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.filepack.read("scene", "MODELS/A.SCENE.MBIN", self.refusing())

    def test_a_copy_from_another_format_is_refused_not_read(self):
        _copy(self.m, self.copy, {("scene", "MODELS/A.SCENE.MBIN"): b"scene-a"}, fmt=1)
        self.m.filepack.forget()
        with self.assertRaises(self.m.gamepath.GamePathError) as caught:
            self.m.filepack.read("scene", "MODELS/A.SCENE.MBIN", self.refusing())
        self.assertIn("another version", str(caught.exception))

    def test_other_errors_are_not_hidden_by_the_copy(self):
        def broken():
            raise ValueError("bad bytes (test)")
        with self.assertRaises(ValueError):
            self.m.filepack.read("scene", "MODELS/A.SCENE.MBIN", broken)

    def test_a_build_never_fills_from_an_old_copy(self):
        self.m.filepack._CAPTURE = {}
        try:
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.filepack.read("scene", "MODELS/A.SCENE.MBIN", self.refusing())
        finally:
            self.m.filepack._CAPTURE = None

    def test_a_build_records_what_it_reads(self):
        self.m.filepack._CAPTURE = {}
        try:
            self.m.filepack.read("scene", "MODELS/B.SCENE.MBIN", lambda: b"b")
            self.m.filepack.remember("geo", "MODELS/B.GEOMETRY.MBIN", None)
            captured = dict(self.m.filepack._CAPTURE)
        finally:
            self.m.filepack._CAPTURE = None
        self.assertEqual(captured, {"scene:models/b.scene.mbin": b"b", "geo:models/b.geometry.mbin": None})

    def test_a_stored_mesh_decodes_to_the_arrays_it_was_packed_from(self):
        m = self.m
        p = np.arange(12, dtype=np.float16).reshape(4, 3)
        codes = np.array([0, 1, 2 ** 31 + 5, 7], np.uint32)
        uv = np.zeros((4, 2), np.float16)
        ix = np.array([0, 1, 2, 2, 3, 0], np.uint16)
        blend = {42: (np.zeros((4, 4), np.uint8), np.ones((4, 4), np.float16))}
        rec = m.model3d._decode_mesh_blob(_mesh_blob([42], [p], [codes], [uv], [ix], skin=([3, 5], blend)))
        pos, nrm, tex, idx = rec["meshes"][42]
        np.testing.assert_array_equal(pos, p)
        np.testing.assert_array_equal(nrm, m.model3d._octa_normals(codes.astype(np.int64)))
        np.testing.assert_array_equal(tex, uv)
        np.testing.assert_array_equal(idx, ix)
        self.assertEqual(idx.dtype, np.uint32)
        self.assertTrue(rec["skinned"])
        np.testing.assert_array_equal(rec["skin"]["ids"], [3, 5])
        bidx, w = rec["skin"]["blend"][42]
        self.assertEqual(bidx.shape, (4, 4))
        self.assertEqual(w.dtype, np.float16)

    def test_install_puts_a_usable_copy_in_place_and_refuses_the_rest(self):
        m = self.m
        mesh = _mesh_blob([1], [np.zeros((3, 3), np.float16)], [np.zeros(3, np.uint32)],
                          [np.zeros((3, 2), np.float16)], [np.arange(3, dtype=np.uint16)])
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "good.zip")
            _copy(m, good, {("mesh", "MODELS/G.GEOMETRY.MBIN"): mesh}, gamepack=b'{"palettes": []}')
            dest = os.path.join(tmp, "installed", "filepack.zip")
            placed = m.filepack.install(good, dest)
            with open(good, "rb") as a, open(dest, "rb") as b:
                self.assertEqual(a.read(), b.read())
            self.assertEqual(os.path.basename(placed["gamepack"]), "gamepack.json")
            with open(placed["gamepack"], "rb") as f:
                self.assertEqual(f.read(), b'{"palettes": []}')
            old = os.path.join(tmp, "old.zip")
            _copy(m, old, {("mesh", "MODELS/G.GEOMETRY.MBIN"): mesh}, fmt=2, gamepack=b"{}")
            with self.assertRaises(ValueError):
                m.filepack.install(old, dest)
            empty = os.path.join(tmp, "empty.zip")
            _copy(m, empty, {("scene", "MODELS/A.SCENE.MBIN"): b"x"}, gamepack=b"{}")
            with self.assertRaises(ValueError):
                m.filepack.install(empty, dest)
            no_parts = os.path.join(tmp, "noparts.zip")
            _copy(m, no_parts, {("mesh", "MODELS/G.GEOMETRY.MBIN"): mesh})
            with self.assertRaises(ValueError):
                m.filepack.install(no_parts, dest)
            m.filepack.forget()

    def test_a_material_and_a_texture_come_from_the_copy_when_locked(self):
        with _locked(self.m) as denied:
            self.assertEqual(self.m.textures.material_file("MODELS/M.MATERIAL.MBIN"), b"material-m")
            self.assertEqual(self.m.shiptex.blob("TEXTURES/X.DDS"), b"dds-x")
            self.assertIsNone(self.m.shiptex.blob("TEXTURES/NONE.DDS"))
        self.assertTrue(denied, "the lock did not apply")

    def test_a_locked_material_is_not_drawn_by_its_name(self):
        """A material the copy does not hold stops the draw; it must not fall back to a guess by name."""
        lock = self.m.gamepath.GamePathError("locked (test)")
        with mock.patch.object(self.m.textures, "material_file", side_effect=lock):
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.model3d._material_class("MODELS/X.MATERIAL.MBIN")

    def test_a_locked_animation_is_not_left_out_of_the_pose(self):
        """A pose that fails to read must stop the ship, not come out parked with no error."""
        lock = self.m.gamepath.GamePathError("locked (test)")
        with mock.patch.object(self.m.anim, "pose_locals", side_effect=lock):
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.anim.driven("fighter", {})


class TheStoredFilesGiveTheSame3DWhenLocked(unittest.TestCase):
    """The 3D view drawn live, then drawn again from the stored copy with the archives locked."""

    @classmethod
    def setUpClass(cls):
        cls.m = _load()
        if not any(os.path.exists(p) for p in cls.m.filepack.PACK_PATHS):
            raise unittest.SkipTest("no stored copy: build one with python -m nms_procgen.filepack")
        try:
            cls.m.gamefiles.banks()
        except cls.m.gamepath.GamePathError as e:
            raise unittest.SkipTest(f"the game's archives are not readable here: {e}")

    def test_ships_are_drawn_the_same_from_the_copy_in_both_states(self):
        m = self.m
        for ship in ("fighter", "multitool"):
            for flying in (False, True):
                live = _model_digest(m.model3d.ship_model(SHIP_SEED, ship, flying=flying))
                with _locked(m) as denied:
                    locked = _model_digest(m.model3d.ship_model(SHIP_SEED, ship, flying=flying))
                self.assertTrue(denied, "the lock did not apply")
                self.assertEqual(live, locked, f"{ship} flying={flying}")

    def test_corvette_modules_are_drawn_the_same_from_the_copy(self):
        m = self.m
        mids = [mid for mid in sorted(m.corvette_parts.catalogue()) if m.corvette_parts.draw_for(mid)][:2]
        self.assertTrue(mids, "no corvette module has a scene to draw")

        def draw(mid):
            modules = [(scene, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), turn)
                       for scene, turn in m.corvette_parts.draw_for(mid)]
            return _model_digest(m.model3d.corvette_model(modules))

        live = [draw(mid) for mid in mids]
        with _locked(m) as denied:
            locked = [draw(mid) for mid in mids]
        self.assertTrue(denied, "the lock did not apply")
        self.assertEqual(live, locked)

    def test_stored_meshes_and_skins_are_the_live_ones(self):
        m = self.m
        _, index = m.filepack._load()
        geos = sorted(k[len("mesh:"):] for k, v in index["files"].items() if k.startswith("mesh:") and v)
        self.assertTrue(geos, "the copy holds no meshes")
        for g in geos[:: max(1, len(geos) // 4)][:4]:
            raw = m.model3d._extract([g]).get(g) or {}
            geo, data = raw.get("geo"), raw.get("data")
            self.assertTrue(geo and data, f"the game has no {g}")
            live = m.model3d._convert(geo, data)
            m.model3d._stored_record.cache_clear()  # a fresh decode from the copy, not one kept from before
            with _locked(m) as denied:
                rec = m.model3d._stored_record(g)
                # The copy answers alone and never asks the archives, so the lock shows in the live read,
                # which has to be refused.
                with self.assertRaises(m.gamepath.GamePathError):
                    m.model3d._extract([g])
            self.assertTrue(denied, "the lock did not apply")
            self.assertIsNotNone(rec, g)
            for h, got in rec["meshes"].items():
                for a, b in zip(got, live[h]):
                    np.testing.assert_array_equal(a, b, err_msg=f"{g} mesh {h}")
            live_skin = m.skin.skin_record(geo, data)
            if live_skin is None:
                self.assertFalse(rec["skinned"], g)
                self.assertIsNone(rec["skin"])
                continue
            self.assertTrue(rec["skinned"], g)
            np.testing.assert_array_equal(rec["skin"]["ids"], live_skin["ids"], err_msg=g)
            if live_skin["blend"] is None:
                self.assertIsNone(rec["skin"]["blend"], g)
                continue
            for h, (bidx, w) in rec["skin"]["blend"].items():
                lb, lw = live_skin["blend"][h]
                np.testing.assert_array_equal(bidx, lb, err_msg=f"{g} blend {h}")
                np.testing.assert_array_equal(w, lw, err_msg=f"{g} weights {h}")

    def test_colour_maps_and_animations_match_the_copy(self):
        m = self.m
        model = m.model3d.ship_model(SHIP_SEED, "fighter", flying=True)
        maps = sorted({tex for _, tex in model["groups"] if tex})[:4]
        anim_path = m.anim.SHIP_ANIMS["fighter"][0].path
        live_maps = [m.shiptex.blob(tex) for tex in maps]
        live_pose = _pose_digest(m.anim.pose_locals(anim_path))
        with _locked(m) as denied:
            locked_maps = [m.shiptex.blob(tex) for tex in maps]
            locked_pose = _pose_digest(m.anim.pose_locals(anim_path))
        self.assertTrue(denied, "the lock did not apply")
        self.assertEqual(live_pose, locked_pose)
        for tex, live, locked in zip(maps, live_maps, locked_maps):
            self.assertIsNotNone(locked, tex)
            self.assertGreaterEqual(_psnr(_rgb(live), _rgb(locked)), COLOUR_FLOOR_DB, tex)

    def test_the_stored_files_are_from_the_installed_build(self):
        m = self.m
        path = next(p for p in m.filepack.PACK_PATHS if os.path.exists(p))
        with zipfile.ZipFile(path) as z:
            stamp = json.loads(z.read("index.json").decode("utf-8"))["exe_build"]
        try:
            now = m.items.exe_stamp()
        except m.gamepath.GamePathError as e:
            raise unittest.SkipTest(f"the exe cannot be read here: {e}")
        self.assertEqual(stamp, now, "the game has been updated: rebuild with python -m nms_procgen.filepack")


if __name__ == "__main__":
    unittest.main(verbosity=2)
