"""The stored 3D game files (nms_procgen/filepack), for a locked install.

    python tests/test_filepack.py

The unit tests make a small copy on the spot and need no game. The comparison against the live game
needs a copy built by `python -m nms_procgen.filepack` and an install that can be read, and skips
when either is missing. A locked install is simulated the way the other lock tests do it: reads under
the game folder are denied, no exe mirror stands in, and the bundled and converted caches are hidden.
"""
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from contextlib import contextmanager
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SHIP_SEED = 0xA547AB958C97E439


def _load():
    """Fresh copies of the modules under test, so no earlier test's patches or caches come along."""
    for name in [m for m in sys.modules if m.startswith(("nms_save", "nms_procgen"))]:
        del sys.modules[name]
    from nms_save import gamefiles, gamepath, items
    from nms_procgen import anim, corvette_parts, filepack, mbin, model3d, shiptex, textures
    return types.SimpleNamespace(gamefiles=gamefiles, gamepath=gamepath, items=items, anim=anim,
                                 corvette_parts=corvette_parts, filepack=filepack, mbin=mbin,
                                 model3d=model3d, shiptex=shiptex, textures=textures)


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


def _copy(path, files, absent=()):
    """Write a stored copy: `files` maps (kind, game path) to bytes, `absent` lists (kind, game path) the game lacks."""
    index = {"exe_build": None, "files": {}}
    with zipfile.ZipFile(path, "w") as z:
        for n, ((kind, name), data) in enumerate(files.items()):
            member = f"{n:05d}.bin"
            z.writestr(member, data)
            index["files"][f"{kind}:{name.replace(chr(92), '/').lower()}"] = member
        for kind, name in absent:
            index["files"][f"{kind}:{name.replace(chr(92), '/').lower()}"] = None
        z.writestr("index.json", json.dumps(index))


def _sha(data):
    return "none" if data is None else hashlib.sha1(data).hexdigest()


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


class TheStoredFilesStandInOnlyWhenTheArchivesAreLocked(unittest.TestCase):
    def setUp(self):
        self.m = _load()
        self.tmp = tempfile.TemporaryDirectory()
        self.copy = os.path.join(self.tmp.name, "filepack.zip")
        _copy(self.copy,
              {("scene", "MODELS/A.SCENE.MBIN"): b"scene-a",
               ("material", "MODELS/M.MATERIAL.MBIN"): b"material-m",
               ("dds", "TEXTURES/X.DDS"): b"dds-x"},
              absent=[("scene", "MODELS/NONE.SCENE.MBIN"), ("dds", "TEXTURES/NONE.DDS")])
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

    def test_a_material_and_a_texture_come_from_the_copy_when_locked(self):
        with _locked(self.m) as denied:
            self.assertEqual(self.m.textures.material_file("MODELS/M.MATERIAL.MBIN"), b"material-m")
            self.assertEqual(self.m.shiptex.blob("TEXTURES/X.DDS"), b"dds-x")
            self.assertIsNone(self.m.shiptex.blob("TEXTURES/NONE.DDS"))
        self.assertTrue(denied, "the lock did not apply")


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

    def test_textures_and_animations_are_the_same_from_the_copy(self):
        m = self.m
        model = m.model3d.ship_model(SHIP_SEED, "fighter", flying=True)
        maps = sorted({tex for _, tex in model["groups"] if tex})[:4]
        anim_path = m.anim.SHIP_ANIMS["fighter"][0].path
        live_maps = [_sha(m.shiptex.blob(tex)) for tex in maps]
        live_pose = _pose_digest(m.anim.pose_locals(anim_path))
        with _locked(m) as denied:
            locked_maps = [_sha(m.shiptex.blob(tex)) for tex in maps]
            locked_pose = _pose_digest(m.anim.pose_locals(anim_path))
        self.assertTrue(denied, "the lock did not apply")
        self.assertEqual(live_maps, locked_maps)
        self.assertEqual(live_pose, locked_pose)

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
