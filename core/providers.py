"""AI provider control panel (Settings): are agy, Codex and Claude Code installed and signed in, which ones run and in what order.

Status checks use each CLI's own cheap auth command (no AI call, no tokens). `test` sends one tiny real request.
`reconnect` opens a console window running the provider's login command (the server runs on the person's own computer)."""
import json, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

from . import ai
from .config import ENV_FILE, cfg

LABEL = {"agy": "agy (Antigravity CLI)", "codex": "Codex CLI", "claude": "Claude Code (Haiku only)"}
NOTE = {"agy": "Tried first by default. Runs in print mode with a sandbox.",
        "codex": "Fallback. Runs read-only with no saved session.",
        "claude": "Opt-in. Runs a Haiku model only, with no tools and no saved session."}
LOGIN = {"agy": "agy", "codex": "codex login", "claude": "claude auth login"}  # agy has no login command: its first screen asks you to sign in


def _bin(name):
    return {"agy": cfg.agy_bin, "codex": cfg.codex_bin, "claude": cfg.claude_bin}[name]


def _run(cmd, timeout=25):
    with tempfile.TemporaryDirectory(prefix="job-auth-", ignore_cleanup_errors=True) as tmp:
        p = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def status(name):
    """{name, label, installed, connected (True / False / None = could not tell), detail}. Never raises."""
    exe = shutil.which(_bin(name))
    out = dict(name=name, label=LABEL[name], note=NOTE[name], installed=bool(exe), connected=None, detail="", login=LOGIN[name])
    if not exe:
        out["detail"] = f"'{_bin(name)}' was not found on this computer."
        return out
    try:
        if name == "claude":
            code, text = _run([exe, "auth", "status"])
            try:
                j = json.loads(text[text.index("{"):text.rindex("}") + 1])
                out["connected"] = bool(j.get("loggedIn"))
                out["detail"] = f"Signed in with {j.get('authMethod', 'an account')}" if out["connected"] else "Not signed in."
            except ValueError:
                out["connected"], out["detail"] = False, "Not signed in."
        elif name == "codex":
            code, text = _run([exe, "login", "status"])
            low = text.lower()
            out["connected"] = code == 0 and "logged in" in low and "not logged in" not in low
            out["detail"] = text.strip().splitlines()[0][:120] if text.strip() else ("Signed in." if out["connected"] else "Not signed in.")
        else:  # agy: no status command; listing models needs a valid session
            code, text = _run([exe, "models"], timeout=40)
            lines = [x for x in text.splitlines() if x.strip() and not x.lower().startswith("fetching")]
            out["connected"] = code == 0 and bool(lines)
            out["detail"] = "Signed in." if out["connected"] else (lines[0][:140] if lines else "Could not list models: probably not signed in.")
    except subprocess.TimeoutExpired:
        out["detail"] = "The check timed out."
    except OSError as e:
        out["detail"] = f"Could not run it: {e}"
    return out


def overview():
    """Order that will be used plus every provider's status (checked in parallel)."""
    with ThreadPoolExecutor(max_workers=3) as ex:
        sts = list(ex.map(status, ai.ALLOWED))
    on = [p for p in cfg.ai_providers if p in ai.ALLOWED]
    for s in sts:
        s["enabled"] = s["name"] in on
    sts.sort(key=lambda s: (on.index(s["name"]) if s["enabled"] else 99, ai.ALLOWED.index(s["name"])))
    return dict(providers=sts, order=on, claude_model=cfg.claude_model)


def test(name):
    """One tiny real request through this provider only. Returns {ok, secs, error}."""
    if name not in ai.ALLOWED:
        return dict(ok=False, error="Unknown provider.")
    t = time.time()
    try:
        out, _ = ai.run('Return a JSON object whose field "answer" is the word ok.',
                        {"type": "object", "additionalProperties": False, "required": ["answer"], "properties": {"answer": {"type": "string"}}},
                        want="answer", providers=[name], timeout=120)
        return dict(ok=True, secs=round(time.time() - t, 1), answer=str(out.get("answer", ""))[:40])
    except Exception as e:
        return dict(ok=False, secs=round(time.time() - t, 1), error=str(e)[:300])


def reconnect(name):
    """Open a console window with the login command. Fixed commands only: nothing from the browser reaches the shell."""
    if name not in LOGIN:
        return dict(ok=False, error="Unknown provider.")
    if sys.platform != "win32":
        return dict(ok=False, error=f"Run this in a terminal: {LOGIN[name]}")
    parts = LOGIN[name].split()
    parts[0] = shutil.which(_bin(name)) or parts[0]
    subprocess.Popen(["cmd", "/c", "start", "", "cmd", "/k", *parts])
    return dict(ok=True, message=f"A window opened running: {LOGIN[name]}. Finish signing in there, then press Check.")


def write_env(updates, path=ENV_FILE):
    """Set KEY=VALUE lines in .env, keeping every other line and comment."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    done = set()
    for i, ln in enumerate(lines):
        k = ln.split("=", 1)[0].strip()
        if "=" in ln and not ln.lstrip().startswith("#") and k in updates:
            lines[i] = f"{k}={updates[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def set_order(names, path=ENV_FILE):
    """Save which providers run and in what order (at least one)."""
    names = list(dict.fromkeys(names))
    if not names or any(n not in ai.ALLOWED for n in names):
        raise ValueError("Pick at least one provider from: " + ", ".join(ai.ALLOWED))
    value = ",".join(names)
    write_env({"AI_PROVIDERS": value}, path)
    cfg._v["AI_PROVIDERS"] = value
    return names
