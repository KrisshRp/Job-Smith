"""Phone access: PIN login per profile, local vs remote requests, the PC-only list, and the real server answering all of it over HTTP."""
import http.client, json, shutil, sys, tempfile, threading, unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from core import auth  # noqa: E402


class ConfigTests(unittest.TestCase):
    def test_allowed_hosts_accepts_a_pasted_url(self):
        from core.config import Config
        c = Config(env_file=Path("nope.env"), environ={"ALLOWED_HOSTS": "https://pc.tail1.ts.net/, Other.TS.net:443 , "})
        self.assertEqual(c.allowed_hosts, ["pc.tail1.ts.net", "other.ts.net"])


class AuthUnitTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.prof = Path(self._t.name) / "ann"
        self.prof.mkdir()
        auth._fails.clear()

    def tearDown(self):
        self._t.cleanup()

    def test_pin_is_hashed_and_needs_six_characters(self):
        with self.assertRaises(ValueError):
            auth.set_pin(self.prof, "123")
        auth.set_pin(self.prof, "s3cret-pin")
        raw = (self.prof / "auth.json").read_text()
        self.assertNotIn("s3cret-pin", raw)
        self.assertTrue(auth.has_pin(self.prof))

    def test_login_session_logout_and_pin_change_signs_phones_out(self):
        self.assertIn("No PIN", auth.login(self.prof, "x")[1])
        auth.set_pin(self.prof, "s3cret-pin")
        self.assertEqual(auth.login(self.prof, "wrong-pin")[1], "Wrong PIN.")
        tok, err, _ = auth.login(self.prof, "s3cret-pin")
        self.assertTrue(tok and not err)
        self.assertTrue(auth.session_ok(self.prof, tok))
        self.assertFalse(auth.session_ok(self.prof, tok + "x"))
        auth.logout(self.prof, tok)
        self.assertFalse(auth.session_ok(self.prof, tok))
        tok, _, _ = auth.login(self.prof, "s3cret-pin")
        auth.set_pin(self.prof, "another-pin")
        self.assertFalse(auth.session_ok(self.prof, tok))

    def test_sessions_expire(self):
        auth.set_pin(self.prof, "s3cret-pin")
        tok, _, _ = auth.login(self.prof, "s3cret-pin", now=1000)
        self.assertTrue(auth.session_ok(self.prof, tok, now=1000 + 86400))
        self.assertFalse(auth.session_ok(self.prof, tok, now=1000 + 31 * 86400))

    def test_five_wrong_tries_lock_the_profile_even_for_the_right_pin(self):
        auth.set_pin(self.prof, "s3cret-pin")
        for _ in range(5):
            auth.login(self.prof, "nope-nope", now=100)
        tok, err, wait = auth.login(self.prof, "s3cret-pin", now=101)
        self.assertIsNone(tok)
        self.assertGreater(wait, 0)
        self.assertTrue(auth.login(self.prof, "s3cret-pin", now=100 + 31)[0])

    def test_classify_local_remote_and_refused(self):
        allowed = ["pc.tail1.ts.net"]
        self.assertEqual(auth.classify({"Host": "127.0.0.1:8765"}, allowed), "local")
        self.assertEqual(auth.classify({"Host": "localhost:8765"}, allowed), "local")
        # through the Tailscale proxy the peer is the PC itself: the forwarding headers and the Host name give it away
        self.assertEqual(auth.classify({"Host": "pc.tail1.ts.net", "X-Forwarded-For": "100.1.2.3"}, allowed), "remote")
        self.assertEqual(auth.classify({"Host": "127.0.0.1:8765", "X-Forwarded-For": "100.1.2.3"}, allowed), None)  # spoofed Host behind a proxy
        self.assertEqual(auth.classify({"Host": "evil.example.com"}, allowed), None)
        self.assertEqual(auth.classify({"Host": "pc.tail1.ts.net"}, []), None)

    def test_gate_rules(self):
        good = lambda n, t: t == "ok" and n == "ann"
        g = lambda origin, m, p, prof="ann", ck=None: auth.gate(origin, m, p, prof, ck or {}, good)[:2]
        self.assertEqual(g("local", "POST", "/api/settings"), (True, 200))
        self.assertEqual(g("remote", "GET", "/static/app.css"), (True, 200))
        self.assertEqual(g("remote", "GET", "/api/config"), (True, 200))
        self.assertEqual(g("remote", "POST", "/api/login"), (True, 200))
        self.assertEqual(g("remote", "GET", "/api/jobs"), (False, 401))
        self.assertEqual(g("remote", "GET", "/api/jobs", ck={"ann": "bad"}), (False, 401))
        self.assertEqual(g("remote", "GET", "/api/jobs", ck={"ann": "ok"}), (True, 200))
        self.assertEqual(g("remote", "GET", "/api/jobs", prof="bob", ck={"ann": "ok"}), (False, 401))  # another profile needs its own PIN
        self.assertEqual(g("remote", "POST", "/api/settings", ck={"ann": "ok"}), (False, 403))  # PC only
        self.assertEqual(g("remote", "POST", "/api/auth/pin", ck={"ann": "ok"}), (False, 403))
        self.assertEqual(g(None, "GET", "/"), (False, 403))


class ServerTests(unittest.TestCase):
    """The real handler on a random port, with a temporary profiles folder."""

    @classmethod
    def setUpClass(cls):
        import server
        from core.config import cfg
        cls.server, cls.cfg = server, cfg
        cls._t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls._t.name)
        shutil.copytree(ROOT / "profiles" / "_template", root / "ann")
        cls._old = dict(cfg._v)
        cfg._v["PROFILES_DIR"] = str(root)
        cfg._v["ALLOWED_HOSTS"] = "pc.tail1.ts.net"
        cls.prof = root / "ann"
        auth._fails.clear()
        auth.set_pin(cls.prof, "s3cret-pin")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.cfg._v.clear()
        cls.cfg._v.update(cls._old)
        cls._t.cleanup()

    def call(self, method, path, body=None, remote=False, cookie=""):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"X-Requested-With": "job-ui", "Content-Type": "application/json"}
        if remote:
            h.update({"Host": "pc.tail1.ts.net", "X-Forwarded-For": "100.1.2.3", "X-Forwarded-Proto": "https"})
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data), r.getheader("Set-Cookie")

    def test_local_needs_nothing(self):
        self.assertEqual(self.call("GET", "/api/auth?profile=ann")[1]["authed"], True)
        self.assertEqual(self.call("GET", "/api/profiles")[0], 200)

    def test_remote_flow_login_then_data_then_pc_only_block(self):
        self.assertEqual(self.call("GET", "/api/jobs?profile=ann", remote=True)[0], 401)
        self.assertEqual(self.call("GET", "/", remote=True)[0], 200)  # the page itself is public, it only shows the login
        st, body, ck = self.call("POST", "/api/login", {"profile": "ann", "pin": "wrong-pin"}, remote=True)
        self.assertFalse(body["ok"])
        self.assertIsNone(ck)
        st, body, ck = self.call("POST", "/api/login", {"profile": "ann", "pin": "s3cret-pin"}, remote=True)
        self.assertTrue(body["ok"])
        self.assertIn("HttpOnly", ck)
        self.assertIn("Secure", ck)
        self.assertIn("SameSite=Strict", ck)
        cookie = ck.split(";")[0]
        self.assertTrue(self.call("GET", "/api/auth?profile=ann", remote=True, cookie=cookie)[1]["authed"])
        self.assertEqual(self.call("GET", "/api/jobs?profile=ann", remote=True, cookie=cookie)[0], 200)
        st, body, _ = self.call("POST", "/api/settings", {"profile": "ann", "drive_folder": ""}, remote=True, cookie=cookie)
        self.assertEqual((st, body["pc_only"]), (403, True))
        self.call("POST", "/api/logout", {"profile": "ann"}, remote=True, cookie=cookie)
        self.assertEqual(self.call("GET", "/api/jobs?profile=ann", remote=True, cookie=cookie)[0], 401)

    def test_wrong_host_is_refused(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/config", headers={"Host": "evil.example.com"})
        self.assertEqual(c.getresponse().status, 403)


if __name__ == "__main__":
    unittest.main()
