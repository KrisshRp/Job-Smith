"""AI runner: prompt + JSON schema in, parsed JSON out. Tries each provider in AI_PROVIDERS order (default agy, then
codex; `claude` is an opt-in alternative and only ever runs a Haiku model). The posting is untrusted, so every call runs in
an empty temp folder with the provider's sandbox or tools off. One function, no retries here (the generate lane retries
with feedback)."""
import json, re, shutil, subprocess, tempfile
from pathlib import Path

from .config import cfg

ALLOWED = ("agy", "codex", "claude")


class AIError(Exception):
    pass


def _values(s):
    """The complete JSON objects written one after another, when the text starts with one (prose in front means it is not that)."""
    dec, s = json.JSONDecoder(), s.strip()
    while s.startswith("{"):
        try:
            v, end = dec.raw_decode(s)
        except ValueError:
            return
        yield v
        s = s[end:].lstrip()


def extract_json(text, want=None):
    """Find the result object in a provider's stdout: plain JSON, fenced JSON, or JSON nested in a wrapper
    ({"result": "<json string>"}, {"structured_output": {...}} ...). `want` = a key the result must contain."""
    def ok(o):
        return isinstance(o, dict) and (want is None or (want in o and not isinstance(o[want], dict)))  # a schema echo has dict values

    def walk(o, depth=0):
        if ok(o):
            return o
        if depth > 4:
            return None
        if isinstance(o, str):
            s = re.sub(r"^```(?:json)?\s*|\s*```$", "", o.strip())
            try:
                return walk(json.loads(s), depth + 1)
            except ValueError:
                # several complete JSON values back to back (agy often writes its answer twice): take the first one that fits
                for v in _values(s):
                    r = walk(v, depth + 1)
                    if r:
                        return r
                return None
        if isinstance(o, dict):
            first = [k for k in ("structured_output", "response", "result") if k in o]  # real answer before anything else
            for k in first + [k for k in o if k not in first and k != "json_schema"]:
                r = walk(o[k], depth + 1)
                if r:
                    return r
        if isinstance(o, list):
            for v in o:
                r = walk(v, depth + 1)
                if r:
                    return r
        return None
    text = (text or "").strip()
    try:
        return walk(json.loads(text))
    except ValueError:
        pass
    for line in reversed(text.splitlines()):  # stream-style output: last JSON line wins
        try:
            r = walk(json.loads(line))
            if r:
                return r
        except ValueError:
            continue
    return walk(text)


def _run(cmd, tmp, timeout, stdin=None):
    p = subprocess.run(cmd, cwd=tmp, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def _agy(prompt, schema, tmp, timeout, want):
    sf = Path(tmp) / "schema.json"
    sf.write_text(json.dumps(schema), encoding="utf-8")
    exe = shutil.which(cfg.agy_bin) or cfg.agy_bin
    code, out, err = _run([exe, "-p", prompt, "--output-format", "json", "--json-schema", str(sf), "--sandbox",
                           "--disable-slash-commands", "--effort", "low"], tmp, timeout)
    if code != 0:
        raise AIError(f"exit {code}: {(err or out).strip()[:300]}")
    obj = extract_json(out, want)
    if obj is None:
        raise AIError(f"no JSON result in output ({len(out)} chars): {out.strip()[:200]} ... {out.strip()[-300:]}")
    return obj


def _codex(prompt, schema, tmp, timeout, want):
    sf, of = Path(tmp) / "schema.json", Path(tmp) / "out.json"
    sf.write_text(json.dumps(schema), encoding="utf-8")
    exe = shutil.which(cfg.codex_bin) or cfg.codex_bin
    code, out, err = _run([exe, "exec", "--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check",
                           "--ignore-user-config", "--output-schema", str(sf), "-o", str(of), "-C", str(tmp), "-"],
                          tmp, timeout, stdin=prompt)
    if code != 0:
        raise AIError(f"exit {code}: {(err or out).strip()[:300]}")
    obj = extract_json(of.read_text(encoding="utf-8") if of.exists() else out, want)
    if obj is None:
        raise AIError("no JSON result in output")
    return obj


def _claude(prompt, schema, tmp, timeout, want):
    """Claude Code in print mode, Haiku only (a frontier model is refused), no tools, no settings, no MCP, no session saved."""
    model = cfg.claude_model
    if "haiku" not in model.lower():
        raise AIError(f"CLAUDE_MODEL must be a Haiku model (got {model})")
    exe = shutil.which(cfg.claude_bin) or cfg.claude_bin
    code, out, err = _run([exe, "-p", "--model", model, "--output-format", "json", "--json-schema", json.dumps(schema),
                           "--tools", "", "--no-session-persistence", "--disable-slash-commands", "--strict-mcp-config",
                           "--setting-sources", ""], tmp, timeout, stdin=prompt)
    if code != 0:
        raise AIError(f"exit {code}: {(err or out).strip()[:300]}")
    obj = extract_json(out, want)
    if obj is not None and want and isinstance(obj.get(want), str) and obj[want].lstrip().startswith("{"):
        inner = extract_json(obj[want], want)  # Haiku sometimes puts the whole answer as JSON text inside one field
        obj = inner or obj
    if obj is None:
        raise AIError(f"no JSON result in output: {out.strip()[:200]}")
    return obj


PROVIDERS = {"agy": _agy, "codex": _codex, "claude": _claude}


def run(prompt, schema, want=None, providers=None, timeout=None, log=None):
    """Returns (result dict, provider name). Raises AIError listing every provider's failure."""
    names = [p for p in (providers or cfg.ai_providers) if p]
    bad = [p for p in names if p not in ALLOWED]
    if bad:
        raise AIError(f"unsupported AI provider {bad}; allowed: {list(ALLOWED)}")
    errors = []
    for name in names:
        with tempfile.TemporaryDirectory(prefix="job-ai-", ignore_cleanup_errors=True) as tmp:
            try:
                return PROVIDERS[name](prompt, schema, tmp, timeout or cfg.ai_timeout, want), name
            except subprocess.TimeoutExpired:
                errors.append(f"{name}: timed out")
            except (AIError, OSError) as e:
                errors.append(f"{name}: {e}")
            if log:
                log(f"  ai provider failed, trying next: {errors[-1][:200]}")
    raise AIError("; ".join(errors) or "no AI provider configured")
