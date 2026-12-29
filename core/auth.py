"""Phone access. The app is local-only by default: a request that comes straight from the PC (Host 127.0.0.1, no proxy headers)
needs no login. Requests that arrive through Tailscale Serve (or any other proxy) are "remote": they must carry the profile's session
cookie, which is issued after the right PIN. One PIN per profile, stored as a salted scrypt hash in profiles/<name>/auth.json (git-ignored
with the rest of the profile). A short list of actions stays PC-only. Pure functions: server.py only wires them to HTTP."""
import hashlib, hmac, json, os, secrets, time
from http.cookies import SimpleCookie
from pathlib import Path

COOKIE = "jsid_"          # + profile name
SESSION_DAYS = 30
MIN_PIN = 6
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "tailscale-user-login")
OPEN_GET = ("/api/config", "/api/profiles", "/api/auth")        # no secrets: app name, profile names, whether you are signed in
OPEN_POST = ("/api/login",)
# actions that need the PC itself (sign-in windows, .env, app settings, PIN changes)
PC_ONLY = ("/api/settings", "/api/google/connect", "/api/google/disconnect", "/api/ai/reconnect", "/api/ai/order", "/api/auth/pin", "/api/auth/signout-all")
LOCK_AFTER, LOCK_SECONDS, LOCK_MAX = 5, 30, 900
_fails = {}  # profile name -> [consecutive failures, locked until (epoch)]


def _file(prof):
    return Path(prof) / "auth.json"


def _load(prof):
    f = _file(prof)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _save(prof, d):
    _file(prof).write_text(json.dumps(d, indent=1), encoding="utf-8")


def _hash(pin, salt):
    return hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def has_pin(prof):
    return bool(_load(prof).get("hash"))


def set_pin(prof, pin):
    """Set or change the PIN. Changing it signs every phone out."""
    pin = str(pin or "")
    if len(pin) < MIN_PIN:
        raise ValueError(f"Use at least {MIN_PIN} characters.")
    salt = os.urandom(16)
    _save(prof, {"salt": salt.hex(), "hash": _hash(pin, salt).hex(), "sessions": []})
    _fails.pop(Path(prof).name, None)


def clear_sessions(prof):
    d = _load(prof)
    if d:
        d["sessions"] = []
        _save(prof, d)


def _sha(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def login(prof, pin, now=None):
    """-> (token, error, wait_seconds). A wrong PIN counts; after 5 in a row the profile is locked for a while (doubling, up to 15 minutes)."""
    now = time.time() if now is None else now
    name = Path(prof).name
    fails = _fails.setdefault(name, [0, 0.0])
    if fails[1] > now:
        return None, "Too many tries. Wait a moment.", int(fails[1] - now) + 1
    d = _load(prof)
    if not d.get("hash"):
        return None, "No PIN is set for this profile. Set one on the PC first (Settings, Phone access).", 0
    ok = hmac.compare_digest(_hash(str(pin or ""), bytes.fromhex(d["salt"])).hex(), d["hash"])
    if not ok:
        fails[0] += 1
        if fails[0] >= LOCK_AFTER:
            wait = min(LOCK_MAX, LOCK_SECONDS * 2 ** ((fails[0] - LOCK_AFTER)))
            fails[1] = now + wait
            return None, "Wrong PIN. Locked for a while.", int(wait)
        return None, "Wrong PIN.", 0
    _fails[name] = [0, 0.0]
    token = secrets.token_urlsafe(32)
    d["sessions"] = [s for s in d.get("sessions", []) if s["exp"] > now][-19:] + [{"h": _sha(token), "exp": int(now + SESSION_DAYS * 86400)}]
    _save(prof, d)
    return token, "", 0


def session_ok(prof, token, now=None):
    now = time.time() if now is None else now
    if not token:
        return False
    h = _sha(token)
    return any(hmac.compare_digest(s["h"], h) and s["exp"] > now for s in _load(prof).get("sessions", []))


def logout(prof, token):
    d = _load(prof)
    if d:
        d["sessions"] = [s for s in d.get("sessions", []) if s["h"] != _sha(token or "")]
        _save(prof, d)


# ---------- requests ----------
def classify(headers, allowed_hosts):
    """'local' = straight from this PC; 'remote' = arrived through a proxy for an allowed host name; None = refuse (wrong Host, DNS rebinding)."""
    get = lambda k: headers.get(k) or headers.get(k.title()) or ""
    host = get("Host").split(":")[0].lower().strip("[]")
    proxied = any(get(h) for h in PROXY_HEADERS)
    if host in ("127.0.0.1", "localhost") and not proxied:
        return "local"
    if host and host in [h.lower() for h in allowed_hosts]:
        return "remote"
    return None


def cookies(header):
    """{profile: token} from the Cookie header."""
    out = {}
    try:
        c = SimpleCookie(header or "")
    except Exception:
        return out
    for k, m in c.items():
        if k.startswith(COOKIE):
            out[k[len(COOKIE):]] = m.value
    return out


def cookie_header(name, token, secure=False, days=SESSION_DAYS):
    return f"{COOKIE}{name}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={days * 86400 if token else 0}" + ("; Secure" if secure else "")


def gate(origin, method, path, profile, cookie_map, valid):
    """-> (allowed, http status, reason). `valid(name, token)` says whether a session cookie is good."""
    if origin is None:
        return False, 403, "bad host"
    if origin == "local" or not path.startswith("/api/"):
        return True, 200, ""
    if (method == "GET" and path in OPEN_GET) or (method == "POST" and path in OPEN_POST):
        return True, 200, ""
    ok = valid(profile, cookie_map.get(profile)) if profile else any(valid(n, t) for n, t in cookie_map.items())
    if not ok:
        return False, 401, "login"
    if method == "POST" and path in PC_ONLY:
        return False, 403, "pc_only"
    return True, 200, ""
