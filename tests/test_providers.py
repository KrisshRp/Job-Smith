"""Settings AI provider panel: status parsing, order saving to .env, safe reconnect."""
import sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ai, providers  # noqa: E402


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self._run, self._which, self._order = providers._run, providers.shutil.which, providers.cfg._v["AI_PROVIDERS"]
        providers.shutil.which = lambda b: "/bin/" + b

    def tearDown(self):
        providers._run, providers.shutil.which, providers.cfg._v["AI_PROVIDERS"] = self._run, self._which, self._order

    def test_status_reads_each_clis_own_answer(self):
        outs = {"claude": (0, 'noise {"loggedIn": true, "authMethod": "claude.ai", "email": "x@y.z"}'), "codex": (0, "Logged in using ChatGPT"),
                "agy": (0, "Fetching available models...\ngemini-x\tGemini")}
        providers._run = lambda cmd, timeout=25: outs[Path(cmd[0]).name]
        s = {n: providers.status(n) for n in ai.ALLOWED}
        self.assertTrue(all(x["connected"] for x in s.values()))
        self.assertNotIn("x@y.z", str(s["claude"]))  # the account email never reaches the screen
        outs.update(claude=(0, '{"loggedIn": false}'), codex=(1, "Not logged in"), agy=(1, "error: please sign in"))
        s = {n: providers.status(n) for n in ai.ALLOWED}
        self.assertEqual([s[n]["connected"] for n in ("claude", "codex", "agy")], [False, False, False])
        self.assertIn("sign in", s["agy"]["detail"])

    def test_missing_binary_is_reported_not_raised(self):
        providers.shutil.which = lambda b: None
        s = providers.status("codex")
        self.assertEqual((s["installed"], s["connected"]), (False, None))

    def test_set_order_writes_env_keeping_other_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("# keep me\nPORT=8765\nAI_PROVIDERS=agy,codex\nCODEX_BIN=codex\n", encoding="utf-8")
            self.assertEqual(providers.set_order(["claude", "agy", "claude"], env), ["claude", "agy"])
            self.assertEqual(env.read_text(encoding="utf-8"), "# keep me\nPORT=8765\nAI_PROVIDERS=claude,agy\nCODEX_BIN=codex\n")
            self.assertEqual(providers.cfg.ai_providers, ["claude", "agy"])
            for bad in ([], ["gpt"], ["agy", "evil; rm"]):
                with self.assertRaises(ValueError):
                    providers.set_order(bad, env)
            providers.write_env({"NEW_KEY": "1"}, env)
            self.assertTrue(env.read_text(encoding="utf-8").endswith("NEW_KEY=1\n"))

    def test_overview_orders_enabled_first(self):
        providers.cfg._v["AI_PROVIDERS"] = "codex,claude"
        providers._run = lambda cmd, timeout=25: (0, '{"loggedIn": true} Logged in models\nm')
        o = providers.overview()
        self.assertEqual([p["name"] for p in o["providers"]], ["codex", "claude", "agy"])
        self.assertEqual([p["enabled"] for p in o["providers"]], [True, True, False])

    def test_reconnect_only_accepts_known_providers(self):
        self.assertFalse(providers.reconnect("agy; calc")["ok"])


if __name__ == "__main__":
    unittest.main()
