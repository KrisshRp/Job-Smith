"""Every UI script must at least parse: one stray quote in a template string blanks the whole app."""
import shutil, subprocess, unittest
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui" / "static"


@unittest.skipUnless(shutil.which("node"), "node not installed")
class UiSyntaxTests(unittest.TestCase):
    def test_scripts_parse(self):
        for f in sorted(UI.glob("*.js")):
            r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{f.name}: {r.stderr[:400]}")


if __name__ == "__main__":
    unittest.main()
