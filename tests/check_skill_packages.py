"""Directory skills, legacy compatibility, resource isolation and actual Python execution."""
import base64
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/sandbox"))
import sandbox_server
import shared_chats
from shared_chats import ApiError


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.args = SimpleNamespace(concurrency=2, cache_dir=self.temp.name + "/cache", cache_max_gb=1,
                                    shared_dir=self.temp.name + "/shared", timeout=10, host_bash=False,
                                    allow_network=False, network_on_request=False, network_name="none", unsafe_local=True)
        self.runner = sandbox_server.Runner(self.args)
        self.store = self.runner.shared
        self.addCleanup(self.store.db.close)
        self.root = self.store.directory / "skills" / "demo"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "templates").mkdir()
        (self.root / "references").mkdir()
        (self.root / "assets").mkdir()
        (self.root / "assets/logo.bin").write_bytes(b"\x00\xff\x80asset")
        (self.root / "SKILL.md").write_text(
            '---\nname: demo\ndescription: >-\n  Build a report\n  using templates\nmetadata:\n  author: example\n---\n\n'
            '# Demo\nRun scripts/report.py and read references/guide.md.\n', encoding="utf-8")
        (self.root / "templates" / "input.txt").write_text("template-v1", encoding="utf-8")
        (self.root / "references" / "guide.md").write_text("REFERENCE_OK", encoding="utf-8")
        (self.root / "scripts" / "report.py").write_text(
            "from pathlib import Path\nroot=Path(__file__).resolve().parent.parent\n"
            "value=(root/'templates/input.txt').read_text()\n"
            "Path('report.txt').write_text('REPORT '+value)\nprint('REPORT '+value)\n", encoding="utf-8")

    def test_metadata_manifest_and_legacy_priority(self):
        (self.root.parent / "demo.md").write_text("Old\nold body\n")
        skill = self.store.get_skill("demo")
        self.assertEqual(skill["format"], "directory")
        self.assertEqual(skill["description"], "Build a report using templates")
        self.assertIn("/work/.skills/demo", skill["body"])
        self.assertIn("scripts/report.py", skill["body"])
        self.assertEqual(len(skill["files"]), 5)
        binary = next(f for f in self.store.skill_files(["demo"]) if f["name"].endswith("assets/logo.bin"))
        self.assertEqual(base64.b64decode(binary["b64"]), b"\x00\xff\x80asset")
        self.assertEqual(self.store.list_skills()["skills"], [{"name": "demo", "description": "Build a report using templates"}])
        self.store.put_skill("legacy", "Classic", "Legacy body")
        self.assertEqual(self.store.get_skill("legacy")["body"], "Legacy body")
        self.assertEqual(self.store.skill_files(["legacy"]), [])

    def test_script_uses_neighbor_template_without_exporting_package(self):
        result = self.runner.run("import runpy; runpy.run_path('.skills/demo/scripts/report.py',run_name='__main__')",
                                 skills=["demo"], session="1-1")
        self.assertEqual(result["exit_code"], 0, result)
        self.assertEqual(result["stdout"].strip(), "REPORT template-v1")
        self.assertEqual([f["name"] for f in result["files"]], ["report.txt"])
        self.assertEqual(base64.b64decode(result["files"][0]["b64"]), b"REPORT template-v1")
        self.assertEqual(self.runner.sessions.load("1-1"), [])

    def test_copies_are_fresh_and_originals_are_preserved(self):
        first = self.runner.run("from pathlib import Path; Path('.skills/demo/templates/input.txt').write_text('changed-copy'); "
                                "Path('.skills/demo/extra.txt').write_text('temporary')", skills=["demo"], session="2-2")
        self.assertEqual(first["exit_code"], 0, first)
        self.assertEqual((self.root / "templates/input.txt").read_text(), "template-v1")
        (self.root / "templates/input.txt").write_text("template-v2")
        second = self.runner.run("from pathlib import Path; print(Path('.skills/demo/templates/input.txt').read_text()); "
                                 "print(Path('.skills/demo/extra.txt').exists())", skills=["demo"], session="2-2")
        self.assertEqual(second["stdout"].splitlines(), ["template-v2", "False"])

    def test_native_http_payload_activates_package(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), sandbox_server.make_handler(self.runner, "test-token"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        req = urllib.request.Request("http://127.0.0.1:%d/run" % server.server_port,
            data=json.dumps({"code": "print(open('.skills/demo/references/guide.md').read())", "skills": ["demo"]}).encode(),
            headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as response:
            result = json.load(response)
        self.assertEqual(result["stdout"].strip(), "REFERENCE_OK")
        self.assertEqual(result["files"], [])

    def test_package_overwrite_keeps_resources_and_delete_removes_both_formats(self):
        with self.assertRaises(ApiError) as error:
            self.store.put_skill("demo", "New", "New body")
        self.assertEqual(error.exception.status, 409)
        self.assertTrue(self.store.put_skill("demo", "New", "New body", overwrite=True)["replaced"])
        self.assertEqual(self.store.get_skill("demo")["description"], "New")
        self.assertTrue((self.root / "scripts/report.py").exists())
        (self.root.parent / "demo.md").write_text("Shadow\nold")
        self.store.delete_skill("demo")
        self.assertFalse(self.root.exists())
        self.assertFalse((self.root.parent / "demo.md").exists())

    def test_reserved_paths_and_bad_activation_are_rejected(self):
        for names in ("demo", ["../demo"], ["demo"] * 4, [None]):
            with self.assertRaises(ApiError):
                self.store.skill_files(names)
        result = self.runner.run("print('must not execute')", skills=["demo"],
                                 files=[{"name": ".skills/demo/SKILL.md", "b64": ""}])
        self.assertIn("reserved", result["error"])

    def test_limits_and_invalid_utf8(self):
        with patch.object(shared_chats, "MAX_PACKAGE_FILES", 2), self.assertRaises(ApiError):
            self.store.get_skill("demo")
        with patch.object(shared_chats, "MAX_PACKAGE_BYTES", 10), self.assertRaises(ApiError):
            self.store.skill_files(["demo"])
        (self.root / "SKILL.md").write_bytes(b"\xff\xfe invalid")
        with self.assertRaises(ApiError):
            self.store.get_skill("demo")
        self.assertEqual(self.store.list_skills()["skills"], [])

    def test_symlink_cannot_read_outside_package(self):
        outside = Path(self.temp.name) / "outside.txt"
        outside.write_text("private")
        try:
            (self.root / "references/leak.txt").symlink_to(outside)
        except OSError:
            self.skipTest("Creating symlinks requires privileges on this Windows host")
        with self.assertRaises(ApiError):
            self.store.skill_files(["demo"])

    def test_installer_replaces_whole_directory_and_keeps_backup(self):
        home = Path(self.temp.name) / "install-home"
        root = home / ".local/share/dgx-sandbox/shared/skills"
        stage = root / ".install-probe"
        (root / "demo").mkdir(parents=True)
        (root / "demo/old.txt").write_text("old")
        (stage / "demo/scripts").mkdir(parents=True)
        (stage / "demo/SKILL.md").write_text("new instructions")
        (stage / "demo/scripts/run.py").write_text("print(42)")
        (stage / "legacy.md").write_text("Description\nBody")
        script = (Path(__file__).resolve().parents[1] / "tools/install-skills.sh").read_text()
        installer = script.split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
        result = subprocess.run([sys.executable, "-c", installer, str(stage)],
                                env=dict(os.environ, HOME=str(home), USERPROFILE=str(home)),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(stage.exists())
        self.assertEqual((root / "demo/SKILL.md").read_text(), "new instructions")
        self.assertTrue((root / "demo/scripts/run.py").is_file())
        self.assertTrue((root / "legacy.md").is_file())
        backups = list(root.glob(".previous-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "demo/old.txt").read_text(), "old")


if __name__ == "__main__":
    unittest.main()
