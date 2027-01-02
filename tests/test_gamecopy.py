"""The game copy: importing it in the app, and a re-read of the game files leaving the user's work alone.

    python tests/test_gamecopy.py
"""
import json
import lzma
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _copy(path, fmt=3):
    """A small game copy in the layout filepack.install reads: one mesh and the part lists."""
    pack = {"exe_build": [1, 2], "descriptors": {"models/x": []}, "palettes": [],
            "scenes": {}, "materials": {}, "lists": {}}
    index = {"format": fmt, "exe_build": [1, 2], "files": {"mesh:x": "00000.bin"}, "gamepack": "gamepack.bin"}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("00000.bin", b"mesh-bytes")
        z.writestr("gamepack.bin", lzma.compress(json.dumps(pack).encode("utf-8")))
        z.writestr("index.json", json.dumps(index))
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        os.environ["NMS_TOOL_CACHE"] = self.dir
        for mod in [m for m in list(sys.modules) if m.startswith(("nms_save", "nms_procgen", "webapp"))]:
            del sys.modules[mod]

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("NMS_TOOL_CACHE", None)


class ReReadKeepsYourWork(Base):
    def test_a_re_read_drops_extracted_game_files_and_keeps_designs_backups_and_copies(self):
        from nms_save import gameversion
        for name in ("models", "icons", "shiptex", "designs", "wgs_backups"):
            os.makedirs(os.path.join(self.dir, name))
            with open(os.path.join(self.dir, name, "file.bin"), "wb") as f:
                f.write(b"x")
        for name in ("settings.json", "build.json", "filepack.zip", "gamepack.json", "exeaddr.json"):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write("{}")

        gameversion.drop_extracted(self.dir)

        self.assertEqual(sorted(os.listdir(self.dir)),
                         ["build.json", "designs", "filepack.zip", "gamepack.json", "settings.json", "wgs_backups"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "designs", "file.bin")))


class ImportAGameCopy(Base):
    def setUp(self):
        super().setUp()
        from nms_procgen import filepack, gamepack
        # Only the copies in this test folder count: a copy built on this PC must not answer for it.
        gone = os.path.join(self.dir, "not-here")
        filepack.PACK_PATHS = (os.path.join(gone, "filepack.zip"), os.path.join(gone, "b", "filepack.zip"),
                               os.path.join(self.dir, "filepack.zip"))
        gamepack.PACK_PATHS = (os.path.join(gone, "gamepack.json"), os.path.join(gone, "b", "gamepack.json"),
                               os.path.join(self.dir, "gamepack.json"))
        filepack.forget()
        gamepack.forget()

    def post(self, body):
        from webapp.app import app
        with mock.patch("webapp.routes.health.health", return_value={"ok": True}):
            return app.test_client().post("/api/gamecopy", json=body)

    def test_a_copy_is_imported_into_the_cache_folder_and_the_readers_find_it(self):
        from nms_procgen import filepack, gamepack
        source = _copy(os.path.join(self.dir, "from-another-pc.zip"))

        reply = self.post({"path": source})

        self.assertEqual(reply.status_code, 200, reply.get_data(as_text=True))
        self.assertTrue(reply.get_json()["ok"])
        self.assertEqual(filepack.installed_at(), os.path.join(self.dir, "filepack.zip"))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "gamepack.json")))
        self.assertTrue(gamepack.has("descriptors"))

    def test_an_empty_path_is_refused_with_a_message(self):
        reply = self.post({"path": "  "})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("Choose", reply.get_json()["error"])

    def test_a_file_that_is_not_a_copy_is_refused_and_nothing_is_written(self):
        junk = os.path.join(self.dir, "notes.txt")
        with open(junk, "w") as f:
            f.write("not a zip")
        reply = self.post({"path": junk})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("is not a game copy", reply.get_json()["error"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "filepack.zip")))

    def test_a_copy_from_another_version_of_the_tool_is_refused(self):
        old = _copy(os.path.join(self.dir, "old.zip"), fmt=2)
        reply = self.post({"path": old})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("rebuild", reply.get_json()["error"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "filepack.zip")))

    def test_a_missing_file_is_refused_with_a_message(self):
        reply = self.post({"path": os.path.join(self.dir, "missing.zip")})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("is not a game copy", reply.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
