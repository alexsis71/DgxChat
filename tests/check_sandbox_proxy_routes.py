"""Check the Caddy migration from the previous allowlist and repeated application."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "tools/sandbox/caddy-update-files-route.sh").read_text(encoding="utf-8")
PATCHER = SCRIPT.split("python3 - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]


class ProxyRoutesTests(unittest.TestCase):
    def patch_config(self, source):
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / "before", Path(directory) / "after"
            before.write_text(source, encoding="utf-8")
            result = subprocess.run([sys.executable, "-c", PATCHER],
                                    env=dict(os.environ, CF=str(before), OUT=str(after)),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return after.read_text(encoding="utf-8")

    def fixture(self):
        source = (ROOT / "docs/sandbox/Caddy-snippet.txt").read_text(encoding="utf-8")
        start = source.index("\t@sbx_control {")
        end = source.index("\t@sbx_run {", start)
        source = source[:start] + source[end:]
        source = source.replace("# Inside the site block (ds888.dscloud.me:8002 { ... }):",
                                "ds888.dscloud.me:8002 {")
        return source + "\n}\n"

    def test_adds_control_routes_and_preserves_auth(self):
        result = self.patch_config(self.fixture())
        control = result.split("\t@sbx_control {", 1)[1].split("\t@sbx_run {", 1)[0]
        self.assertIn("method GET POST", control)
        self.assertIn("path /dgx/status /services/images /services/images/*", control)
        self.assertIn("reverse_proxy 10.8.0.10:8020", control)
        self.assertIn("response_header_timeout 45s", control)
        self.assertIn("header_up Authorization", control)
        self.assertIn('header Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-api-key}"', result)
        self.assertIn('respond "Not found" 404', result)
        self.assertIn("path /run", result)

    def test_migration_is_idempotent(self):
        first = self.patch_config(self.fixture())
        self.assertEqual(self.patch_config(first), first)
        self.assertEqual(first.count("handle @sbx_control {"), 1)


if __name__ == "__main__":
    unittest.main()
