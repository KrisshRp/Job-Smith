"""App settings from one place: the project's .env file (real environment variables override it).

    from core.config import cfg
    cfg.app_name, cfg.port, cfg.ai_providers, cfg.google_client_id ...

Stdlib only (small KEY=VALUE parser). Secrets live in .env, which is git-ignored; .env.example is the template.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"


def read_env_file(path=ENV_FILE):
    out = {}
    if not Path(path).exists():
        return out
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


class Config:
    DEFAULTS = {
        "APP_NAME": "Jobsmith", "APP_TAGLINE": "find - score - apply", "APP_AUTHOR": "", "APP_VERSION": "0.2.0",
        "HOST": "127.0.0.1", "PORT": "8765", "ALLOWED_HOSTS": "", "KEEP_AWAKE": "0", "PROFILES_DIR": "profiles", "DEFAULT_PROFILE": "",
        "AI_PROVIDERS": "agy,codex", "AGY_BIN": "agy", "CODEX_BIN": "codex", "CLAUDE_BIN": "claude", "CLAUDE_MODEL": "claude-haiku-5-5",
        "AI_TIMEOUT_SECONDS": "300",
        "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "",
    }

    def __init__(self, env_file=ENV_FILE, environ=None):
        file_vals = read_env_file(env_file)
        environ = os.environ if environ is None else environ
        self._v = {k: environ.get(k, file_vals.get(k, d)) for k, d in self.DEFAULTS.items()}

    def get(self, key):
        return self._v[key]

    app_name = property(lambda s: s._v["APP_NAME"])
    app_tagline = property(lambda s: s._v["APP_TAGLINE"])
    app_author = property(lambda s: s._v["APP_AUTHOR"])
    app_version = property(lambda s: s._v["APP_VERSION"])
    host = property(lambda s: s._v["HOST"])
    port = property(lambda s: int(s._v["PORT"]))
    keep_awake = property(lambda s: s._v["KEEP_AWAKE"].strip().lower() in ("1", "true", "yes", "on"))
    default_profile = property(lambda s: s._v["DEFAULT_PROFILE"])
    agy_bin = property(lambda s: s._v["AGY_BIN"])
    codex_bin = property(lambda s: s._v["CODEX_BIN"])
    claude_bin = property(lambda s: s._v["CLAUDE_BIN"])
    claude_model = property(lambda s: s._v["CLAUDE_MODEL"])
    ai_timeout = property(lambda s: int(s._v["AI_TIMEOUT_SECONDS"]))
    google_client_id = property(lambda s: s._v["GOOGLE_CLIENT_ID"])
    google_client_secret = property(lambda s: s._v["GOOGLE_CLIENT_SECRET"])

    @property
    def allowed_hosts(self):
        """Host names the app answers to besides localhost, e.g. my-pc.tail1234.ts.net (phone access through Tailscale Serve)."""
        out = []
        for h in self._v["ALLOWED_HOSTS"].split(","):  # forgiving: a pasted URL, a trailing slash or a port still means the same name
            h = h.strip().lower()
            h = h.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0].rsplit("@", 1)[-1]
            h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
            if h:
                out.append(h)
        return out

    @property
    def ai_providers(self):
        return [p.strip() for p in self._v["AI_PROVIDERS"].split(",") if p.strip()]

    @property
    def profiles_dir(self):
        p = Path(self._v["PROFILES_DIR"])
        return p if p.is_absolute() else ROOT / p

    def public(self):
        """Safe to send to the browser: identity only, never secrets."""
        return {"name": self.app_name, "tagline": self.app_tagline, "author": self.app_author, "version": self.app_version}


cfg = Config()
