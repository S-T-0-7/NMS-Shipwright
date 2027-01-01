"""Ships and colours from the stored game data (nms_procgen/gamepack), for a locked install.

    python tests/test_gamepack.py

The stored copy is made here from the installed game, so the tests that compare against the live
game skip when it cannot be read. A locked install is simulated the way the other lock tests do it:
reads under the game folder are denied, no exe mirror stands in, and the bundled folder is hidden.
"""
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SEEDS = [0xA547AB958C97E439, 0xDABDF53F4A1E40C3, 0x498F1B99E01FF550, 0x12345678ABCDEF01]


def _load():
    """Fresh copies of the modules under test, so no earlier test's patches or caches come along."""
    for name in [m for m in sys.modules if m.startswith(("nms_save", "nms_procgen"))]:
        del sys.modules[name]
    from nms_save import gamefiles, gamemeta, gamepath, items
    from nms_procgen import gamepack, generator, mbin, shiptex, textures
    return types.SimpleNamespace(gamefiles=gamefiles, gamemeta=gamemeta, gamepath=gamepath, items=items,
                                 gamepack=gamepack, generator=generator, mbin=mbin, shiptex=shiptex,
                                 textures=textures)


def _clear_caches(m):
    """Drop every cached answer and the archive memo, so the next read starts from nothing."""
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
    m.gamepack.forget()


@contextmanager
def _locked(m):
    """Archives and exe both unreadable, no exe mirror, the bundled folder hidden."""
    _clear_caches(m)
    with tempfile.TemporaryDirectory() as hidden, \
            mock.patch.object(m.gamepath, "_can_read", lambda path: False), \
            mock.patch.object(m.gamefiles, "mirror_ok", lambda: False), \
            mock.patch.object(m.mbin, "_BUNDLED", hidden):
        try:
            yield
        finally:
            _clear_caches(m)


class TheStoredCopyGivesTheSameShipsAndColoursWhenLocked(unittest.TestCase):
    """Built here from the installed game, then read back with the archives and the exe denied."""

    @classmethod
    def setUpClass(cls):
        cls.m = _load()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.copy = os.path.join(cls.tmp.name, "gamepack.json")
        try:
            cls.m.gamepack.build(cls.copy)
        except cls.m.gamepath.GamePathError as e:
            cls.tmp.cleanup()
            raise unittest.SkipTest(f"the game's archives are not readable here: {e}")
        cls.saved = cls.m.gamepack.PACK_PATHS
        cls.m.gamepack.PACK_PATHS = (cls.copy,)

    @classmethod
    def tearDownClass(cls):
        cls.m.gamepack.PACK_PATHS = cls.saved
        _clear_caches(cls.m)
        cls.tmp.cleanup()

    def _ships_and_colours(self):
        m = self.m
        out = {}
        for ship in sorted(m.generator.ROOTS):
            out[("parts", ship)] = m.generator.all_parts(ship)
            for seed in SEEDS:
                out[("gen", ship, seed)] = m.generator.generate(seed, ship)
                out[("look", ship, seed)] = m.textures.ship_look(seed, ship)
        out[("modes",)] = m.textures.mode_names()
        return out

    def test_ships_and_colours_come_out_the_same_with_the_archives_locked(self):
        _clear_caches(self.m)
        live = self._ships_and_colours()
        with _locked(self.m):
            locked = self._ships_and_colours()
        self.assertEqual(sorted(live), sorted(locked))
        for key in live:
            self.assertEqual(live[key], locked[key], key)

    def test_every_scene_material_and_list_the_copy_holds_reads_the_same_when_locked(self):
        m = self.m
        with open(self.copy, encoding="utf-8") as f:
            stored = json.load(f)

        def probe():
            out = {}
            for k in stored["scenes"]:
                out[("scene", k)] = m.textures.scene_nodes(k)
            for k in stored["materials"]:
                out[("maps", k)] = m.textures.material_entry(k)["maps"]
            for k in stored["lists"]:
                out[("list", k)] = m.textures.texture_list(k)
            return out

        _clear_caches(m)
        live = probe()
        with _locked(m):
            locked = probe()
        self.assertEqual([], [k for k in live if live[k] != locked[k]][:5])


class TheStoredCopyIsFromTheInstalledBuild(unittest.TestCase):
    def test_the_copy_on_this_pc_matches_the_game_installed_here(self):
        m = _load()
        if not os.path.exists(m.gamepack.PACK_PATHS[1]):
            self.skipTest("no stored copy has been built on this PC")
        try:
            stamp = m.items.exe_stamp()
        except m.gamepath.GamePathError:
            self.skipTest("the game's exe is not readable here")
        self.assertEqual(m.gamepack.section("exe_build"), stamp,
                         "the game changed since the stored copy was made: rebuild it with gamepack.build()")


class _CopyTest(unittest.TestCase):
    """Points the stored copy at a small file written by the test, and restores it afterwards."""

    def setUp(self):
        self.m = _load()
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = self.m.gamepack.PACK_PATHS

    def tearDown(self):
        self.m.gamepack.PACK_PATHS = self.saved
        _clear_caches(self.m)
        self.tmp.cleanup()

    def copy(self, data):
        path = os.path.join(self.tmp.name, "gamepack.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.m.gamepack.PACK_PATHS = (path,)
        _clear_caches(self.m)

    def no_copy(self):
        self.m.gamepack.PACK_PATHS = (os.path.join(self.tmp.name, "none", "gamepack.json"),)
        _clear_caches(self.m)

    def refusing(self):
        def live():
            raise self.m.gamepath.GamePathError("the archives are locked (test)")
        return live


class ReadOrPackOnlyFallsBackWhenTheInstallIsLocked(_CopyTest):
    def test_the_archives_answer_when_they_read(self):
        self.copy({"palettes": [1]})
        self.assertEqual([2], self.m.gamepack.read_or_pack("palettes", lambda: [2]))

    def test_a_locked_install_is_answered_from_the_copy(self):
        self.copy({"palettes": [1]})
        self.assertEqual([1], self.m.gamepack.read_or_pack("palettes", self.refusing()))

    def test_a_stored_absence_is_an_answer(self):
        self.copy({"scenes": {"a.scene.mbin": None}})
        self.assertIsNone(self.m.gamepack.read_or_pack("scenes", self.refusing(), "a.scene.mbin"))

    def test_a_key_the_copy_never_stored_is_an_error_not_a_quiet_miss(self):
        self.copy({"scenes": {}})
        with self.assertRaises(self.m.gamepath.GamePathError):
            self.m.gamepack.read_or_pack("scenes", self.refusing(), "b.scene.mbin")

    def test_with_no_copy_the_lock_is_reported(self):
        self.no_copy()
        with self.assertRaises(self.m.gamepath.GamePathError):
            self.m.gamepack.read_or_pack("palettes", self.refusing())

    def test_other_errors_are_not_hidden_by_the_copy(self):
        self.copy({"palettes": [1]})

        def broken():
            raise ValueError("bad bytes (test)")
        with self.assertRaises(ValueError):
            self.m.gamepack.read_or_pack("palettes", broken)


class TheDescriptorsComeFromTheCopyOnlyWhenLocked(_CopyTest):
    def test_a_locked_install_reads_the_part_trees_from_the_copy(self):
        self.copy({"descriptors": {}})
        with _locked(self.m):
            self.assertEqual(self.m.mbin.PACKED, self.m.mbin.gamedata_dir("spacecraft"))

    def test_a_scene_reference_maps_to_its_key_in_the_copy(self):
        self.copy({"descriptors": {"models/common/spacecraft/foo/bar.descriptor.mbin": []}})
        with _locked(self.m):
            self.assertEqual("models/common/spacecraft/foo/bar.descriptor.mbin",
                             self.m.mbin.ref_to_descriptor("MODELS/COMMON/SPACECRAFT/FOO/BAR.SCENE.MBIN"))

    def test_a_locked_install_with_no_copy_is_refused(self):
        self.no_copy()
        with _locked(self.m):
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.mbin.gamedata_dir("spacecraft")

    def test_ships_and_colours_refuse_with_no_copy_and_a_locked_install(self):
        self.no_copy()
        ship = sorted(self.m.generator.ROOTS)[0]
        with _locked(self.m):
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.generator.generate(SEEDS[0], ship)
            with self.assertRaises(self.m.gamepath.GamePathError):
                self.m.textures.ship_look(SEEDS[0], ship)


class AnEntryThatCannotBeWrittenIsNotAShortCopy(unittest.TestCase):
    """Windows refuses a path that is too long with the same error as a missing file. A refused
    write has to stop the copy with an error, not pass as a short folder stamped complete."""

    def test_a_refused_write_is_an_error_and_leaves_no_stamp(self):
        m = _load()
        entries = [("models/ok/a.mbin", b"a"), ("models/refused/b.mbin", b"b"), ("models/ok/c.mbin", b"c")]

        class FakePak:
            def __init__(self, path):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract(self, filters):
                return iter(entries)

        real_makedirs = os.makedirs

        def refusing(path, *args, **kwargs):
            if "refused" in path:
                raise FileNotFoundError(2, "No such file or directory", path)
            return real_makedirs(path, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("hgpaktool.HGPAKFile", FakePak), \
                mock.patch("os.makedirs", refusing):
            dest = os.path.join(tmp, "copy")
            stamp_file = os.path.join(dest, "_stamp_test.json")
            with self.assertRaises(m.gamefiles.GameFileError):
                m.gamefiles._extract_locked(dest, ["models/*.mbin"], os.path.join(tmp, "absent.pak"),
                                            [os.path.join(tmp, "fake.pak")], ["stamp"], stamp_file, True)
            self.assertFalse(os.path.exists(stamp_file))


if __name__ == "__main__":
    unittest.main(verbosity=2)
