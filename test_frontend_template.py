"""Pure frontend assembly contracts; no account files or browser required."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bridge_frontend


class FrontendTemplateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.frontend = Path(self.directory.name)
        self.write("bridge.html", "<style>__BRIDGE_CSS__</style><script>__BRIDGE_JS__</script>")
        self.write("bridge.css", "body { color: red; }\n")
        self.write("accounts.js", "/* account controller */")
        self.write("bridge.js", r"const data = __DATA__; const pattern = /\w+/;")
        self.asset_path = patch.object(bridge_frontend, "_FRONTEND", self.frontend)
        self.asset_path.start()
        self.addCleanup(self.asset_path.stop)

    def write(self, name, text):
        (self.frontend / name).write_text(text, encoding="utf-8")

    def test_inlines_assets_and_preserves_runtime_tokens_and_backslashes(self):
        html = bridge_frontend.load_template()
        self.assertEqual(html, "<style>body { color: red; }\n</style>"
                         "<script>/* account controller */\n" +
                         r"const data = __DATA__; const pattern = /\w+/;</script>")

    def test_reads_fresh_same_length_asset_changes(self):
        before = bridge_frontend.load_template()
        self.write("bridge.css", "body { color: tan; }\n")
        after = bridge_frontend.load_template()
        self.assertEqual(len(before), len(after))
        self.assertNotEqual(before, after)

    def test_does_not_recursively_replace_tokens_inside_assets(self):
        self.write("bridge.css", 'body::after { content: "__BRIDGE_JS__"; }')
        self.assertIn('content: "__BRIDGE_JS__"', bridge_frontend.load_template())

    def test_rejects_missing_or_duplicate_assembly_tokens(self):
        for shell in ("__BRIDGE_CSS__", "__BRIDGE_CSS____BRIDGE_JS____BRIDGE_JS__"):
            with self.subTest(shell=shell):
                self.write("bridge.html", shell)
                with self.assertRaises(ValueError):
                    bridge_frontend.load_template()

    def test_missing_asset_fails_explicitly(self):
        (self.frontend / "bridge.js").unlink()
        with self.assertRaises(FileNotFoundError):
            bridge_frontend.load_template()


if __name__ == "__main__":
    unittest.main()
