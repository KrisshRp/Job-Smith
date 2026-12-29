#!/usr/bin/env python
"""Local UI server (stdlib only; use case 2). A thin web layer over core/: it holds no pipeline logic.

    .venv/Scripts/python scripts/server.py        # host and port come from .env (default http://127.0.0.1:8765)

Serves ui/static and a small JSON API. POST routes require the X-Requested-With header (blocks cross-site form
posts) and only loopback Host headers are accepted. Everything user-specific lives in profiles/<user>/.
"""
import argparse, json, re, sys, threading, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
import gdocs  # noqa: E402
import gmail  # noqa: E402
from core import auth, backup, db, fetch, gen, learn, pipeline, store
from core import cvedits, cvimport, keywords, mail, providers, profile as profile_io, targets as targets_io, views  # noqa: E402
from core.config import cfg  # noqa: E402

STATIC = ROOT / "ui" / "static"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
         ".svg": "image/svg+xml", ".json": "application/json", ".png": "image/png", ".webmanifest": "application/manifest+json"}


def profile_dir(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name or "") or name == "_template":
        raise ValueError("bad profile name")
    p = cfg.profiles_dir / name
    if not (p / "profile.json").exists():
        raise ValueError(f"profile '{name}' not found")
    return p


def list_profiles():
    return sorted(p.name for p in cfg.profiles_dir.iterdir() if (p / "profile.json").exists() and p.name != "_template")


def read_json(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def agreement(rows, marks):
    """How often the user's own apply/skip mark matches the score band (>=60 = apply)."""
    n = hit = 0
    for r in rows:
        m = marks.get(r["key"])
        if r["score"] is None or m not in ("apply", "applied", "skip"):
            continue
        n += 1
        hit += (r["score"] >= 60) == (m in ("apply", "applied"))
    return {"marked": n, "agree": hit, "pct": round(100 * hit / n) if n else None}


def state(prof):
    data = pipeline.build_data(prof)
    conn = db.connect(prof)
    marks = store.get_marks(conn)
    st = gdocs.load_settings(prof)
    cfgd = read_json(prof / "cv_domains.json", {})
    cvs = store.get_domain_cvs(conn)
    conn.close()
    data.update(
        marks=marks, agreement=agreement(data["rows"], marks),
        settings={"drive_folder": st.get("drive_folder", ""), "template_doc": st.get("template_doc", ""),
                  "folder_ok": bool(gdocs.parse_drive_id(st.get("drive_folder", ""))),
                  "template_ok": bool(gdocs.parse_drive_id(st.get("template_doc", "")))},
        google=gdocs.status(prof),
        domains=[{"key": k, "label": v.get("label", k), "headline": v.get("headline", ""), "summary": v.get("summary", ""),
                  "projects": v.get("keep_projects", []), "built": cvs.get(k)} for k, v in cfgd.get("domains", {}).items()])
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "JobUI/0.2"

    def log_message(self, fmt, *args):  # quiet
        pass

    def send(self, code, body, ctype="application/json", cookie=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def origin(self):
        """'local' (straight from this PC), 'remote' (through the Tailscale proxy) or None (refused)."""
        return auth.classify(self.headers, cfg.allowed_hosts)

    def allowed(self, method, path, pname):
        """Local requests pass; remote ones need the profile's session cookie. Sends the refusal itself and returns False."""
        def valid(name, token):
            try:
                return auth.session_ok(profile_dir(name), token)
            except ValueError:
                return False
        ok, code, why = auth.gate(self.origin(), method, path, pname, auth.cookies(self.headers.get("Cookie")), valid)
        if not ok and why == "bad host":
            host = (self.headers.get("Host") or "").split(":")[0]
            print(f"Refused a request for host '{host}'. For phone access put exactly that name in ALLOWED_HOSTS in .env and restart.", flush=True)
            return self.send(403, {"error": f"bad host: '{host}' is not in ALLOWED_HOSTS", "login": False, "pc_only": False})
        if not ok:
            self.send(code, {"error": {"login": "Sign in with your PIN.", "pc_only": "This needs the PC itself."}.get(why, why), "login": why == "login", "pc_only": why == "pc_only"})
        return ok

    def secure(self):
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def do_GET(self):
        u = urlparse(self.path)
        if not self.allowed("GET", u.path, parse_qs(u.query).get("profile", [""])[0]):
            return
        try:
            if u.path == "/api/auth":
                name = parse_qs(u.query).get("profile", [""])[0]
                prof = profile_dir(name)
                origin = self.origin()
                tok = auth.cookies(self.headers.get("Cookie")).get(name)
                return self.send(200, {"local": origin == "local", "has_pin": auth.has_pin(prof), "authed": origin == "local" or auth.session_ok(prof, tok),
                                       "allowed_hosts": cfg.allowed_hosts, "min_pin": auth.MIN_PIN})
            if u.path == "/api/config":
                return self.send(200, cfg.public())
            if u.path == "/api/profiles":
                return self.send(200, {"profiles": list_profiles(), "default": cfg.default_profile})
            if u.path == "/api/state":
                q = parse_qs(u.query)
                return self.send(200, state(profile_dir(q.get("profile", [""])[0])))
            if u.path == "/api/deck":
                q = parse_qs(u.query)
                return self.send(200, views.deck(profile_dir(q.get("profile", [""])[0]), q.get("kind", ["main"])[0]))
            if u.path == "/api/job":
                q = parse_qs(u.query)
                return self.send(200, views.job_detail(profile_dir(q.get("profile", [""])[0]), q.get("key", [""])[0]))
            if u.path == "/api/apps":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                return self.send(200, views.apps_page(profile_dir(q.get("profile", "")), q.get("f", "all"),
                                                             int(q.get("page", 1) or 1), int(q.get("size", 25) or 25)))
            if u.path == "/api/backup":
                return self.send(200, backup.info(profile_dir(parse_qs(u.query).get("profile", [""])[0])))
            if u.path == "/api/export.csv":
                return self.send(200, backup.export_csv(profile_dir(parse_qs(u.query).get("profile", [""])[0])), "text/csv; charset=utf-8")
            if u.path == "/api/ai":
                return self.send(200, providers.overview())
            if u.path == "/api/keywords":
                q = parse_qs(u.query)
                try:
                    return self.send(200, {"plan": keywords.analyse(profile_dir(q.get("profile", [""])[0]), q.get("key", [""])[0])})
                except KeyError:
                    return self.send(404, {"error": "unknown job"})
            if u.path == "/api/cv/edits":
                q = parse_qs(u.query)
                try:
                    edits, plan = cvedits.propose(profile_dir(q.get("profile", [""])[0]), q.get("key", [""])[0])
                except KeyError:
                    return self.send(404, {"error": "unknown job"})
                return self.send(200, {"edits": edits, "coverage": plan["coverage"] if plan else None})
            if u.path == "/api/focus":
                return self.send(200, {"focus": views.focus_list(profile_dir(parse_qs(u.query).get("profile", [""])[0]))})
            if u.path == "/api/home":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                return self.send(200, views.home(profile_dir(q.get("profile", "")), days=int(q.get("days", 14) or 14)))
            if u.path == "/api/jobs":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                return self.send(200, views.jobs_page(profile_dir(q.get("profile", "")), q.get("tab", "apply"), q.get("q", ""), q.get("src", ""),
                                                      q.get("fresh", ""), q.get("sort", "score"), int(q.get("page", 1)), int(q.get("size", 25)),
                                                      q.get("weak") == "1"))
            if u.path == "/api/vocab":
                return self.send(200, {"terms": learn.propose(profile_dir(parse_qs(u.query).get("profile", [""])[0]))})
            if u.path == "/api/mail":
                p = profile_dir(parse_qs(u.query).get("profile", [""])[0])
                return self.send(200, {**mail.status(p), "sync": gmail.sync_status(p), "gmail": gdocs.status(p)["gmail"]})
            if u.path == "/api/search":
                p = profile_dir(parse_qs(u.query).get("profile", [""])[0])
                return self.send(200, {"targets": targets_io.load(p), **targets_io.boards(p)})
            if u.path == "/api/profile":
                p = profile_dir(parse_qs(u.query).get("profile", [""])[0])
                return self.send(200, {"data": profile_io.load(p), "years": round(pipeline.rules.years_exp(profile_io.load(p)), 1)})
            if u.path == "/api/apply":
                return self.send(200, gen.status(profile_dir(parse_qs(u.query).get("profile", [""])[0])))
            if u.path == "/api/fetch":
                return self.send(200, fetch.status(profile_dir(parse_qs(u.query).get("profile", [""])[0])))
            if u.path == "/manifest.webmanifest":  # installable on a phone: name and colours follow .env
                icons = [{"src": f"/static/icons/{n}", "sizes": z, "type": "image/png", **({"purpose": "maskable"} if "maskable" in n else {})}
                         for n, z in (("icon-192.png", "192x192"), ("icon-512.png", "512x512"), ("icon-maskable-512.png", "512x512"))]
                return self.send(200, {"name": cfg.app_name, "short_name": cfg.app_name[:12], "start_url": "/", "display": "standalone", "orientation": "portrait",
                                       "background_color": "#09090b", "theme_color": "#09090b", "description": cfg.app_tagline, "icons": icons}, "application/manifest+json")
            rel = "index.html" if u.path == "/" else u.path.removeprefix("/static/").lstrip("/")
            f = (STATIC / rel).resolve()
            if STATIC.resolve() not in f.parents or not f.is_file() or f.suffix not in TYPES:
                return self.send(404, {"error": "not found"})
            return self.send(200, f.read_bytes(), TYPES[f.suffix])
        except Exception as e:
            return self.send(400, {"error": str(e)})

    def do_POST(self):
        if self.origin() is None or self.headers.get("X-Requested-With") != "job-ui":
            return self.send(403, {"error": "forbidden"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            path = urlparse(self.path).path
            if not self.allowed("POST", path, body.get("profile", "")):
                return
            prof = profile_dir(body.get("profile", ""))
            name = prof.name
            if path == "/api/login":
                token, err, wait = auth.login(prof, body.get("pin", ""))
                if not token:
                    return self.send(200, {"ok": False, "error": err, "wait": wait})
                return self.send(200, {"ok": True}, cookie=auth.cookie_header(name, token, self.secure()))
            if path == "/api/logout":
                auth.logout(prof, auth.cookies(self.headers.get("Cookie")).get(name))
                return self.send(200, {"ok": True}, cookie=auth.cookie_header(name, "", self.secure()))
            if path == "/api/auth/pin":
                try:
                    auth.set_pin(prof, body.get("pin", ""))
                except ValueError as e:
                    return self.send(200, {"ok": False, "error": str(e)})
                return self.send(200, {"ok": True})
            if path == "/api/auth/signout-all":
                auth.clear_sessions(prof)
                return self.send(200, {"ok": True})
            if path == "/api/mark":
                conn = db.connect(prof)
                try:
                    store.set_mark(conn, body["key"], body.get("mark", ""))
                    conn.commit()
                finally:
                    conn.close()
                return self.send(200, {"ok": True})
            if path == "/api/settings":
                patch = {k: str(body.get(k, "")).strip() for k in ("drive_folder", "template_doc") if k in body}
                for k, v in patch.items():
                    if v and not gdocs.parse_drive_id(v):
                        return self.send(200, {"ok": False, "error": f"'{k}' is not a Google Drive/Docs link or id"})
                gdocs.save_settings(prof, patch)
                return self.send(200, {"ok": True})
            if path == "/api/swipe":
                return self.send(200, {"ok": True, "retrained": learn.swipe(prof, body["key"], body.get("decision", ""))})
            if path == "/api/swipe/many":
                return self.send(200, {"ok": True, **learn.swipe_many(prof, body.get("keys", []), body.get("decision", "like"))})
            if path == "/api/unmark":
                learn.unmark(prof, body["key"])
                return self.send(200, {"ok": True})
            if path == "/api/undo":
                return self.send(200, {"ok": True, "key": learn.undo(prof)})
            if path == "/api/learn":
                return self.send(200, {"ok": True, "retrained": learn.retrain(prof, force=True)})
            if path == "/api/vocab/decide":
                learn.decide_term(prof, body["term"], body.get("status", ""))
                return self.send(200, {"ok": True})
            if path == "/api/mail/sync":
                return self.send(200, gmail.start_sync(prof))
            if path == "/api/mail/dismiss":
                mail.dismiss(prof, body["id"], bool(body.get("on", True)))
                return self.send(200, {"ok": True})
            if path == "/api/cv/import":  # read the file, ask the AI, check against the text; nothing is saved
                try:
                    import base64
                    data = base64.b64decode(body.get("data", ""), validate=False)
                    return self.send(200, {"ok": True, **cvimport.analyse(prof, body.get("name", ""), data, log=lambda *_: None)})
                except cvimport.CvError as e:
                    return self.send(200, {"ok": False, "error": str(e)})
            if path == "/api/cv/import/apply":
                try:
                    res = cvimport.apply(prof, body["proposal"], body.get("choices", {}))
                except (ValueError, TypeError, KeyError) as e:
                    return self.send(200, {"ok": False, "error": str(e)})
                if "profile" in res["saved"]:
                    pipeline.score_all(prof, redo=True, log=lambda *_: None)
                    gen.resign(prof)
                return self.send(200, {"ok": True, **res})
            if path == "/api/backup":
                backup.make(prof)
                return self.send(200, {"ok": True, **backup.info(prof)})
            if path == "/api/ai/test":
                return self.send(200, providers.test(body.get("name", "")))
            if path == "/api/ai/reconnect":
                return self.send(200, providers.reconnect(body.get("name", "")))
            if path == "/api/ai/order":
                try:
                    return self.send(200, {"ok": True, "order": providers.set_order(body.get("order", []))})
                except ValueError as e:
                    return self.send(200, {"ok": False, "error": str(e)})
            if path in ("/api/cv/edits/apply", "/api/cv/edits/revert"):
                try:
                    edits = cvedits.set_applied(prof, body["key"], body.get("ids", [])) if path.endswith("apply") else cvedits.revert(prof, body["key"], body["id"])
                except (ValueError, KeyError) as e:
                    return self.send(200, {"ok": False, "error": str(e)})
                with db.session(prof) as c:
                    built = c.execute("SELECT a.cv_open_url FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.key=?", (body["key"],)).fetchone()
                rebuilt, err = False, ""
                if built and built["cv_open_url"]:  # a CV already exists: build it again with the edits that are applied now
                    rebuilt = gen.set_cv(prof, body["key"], gdocs.build_job_cv)
                    if not rebuilt:
                        with db.session(prof) as c:
                            err = c.execute("SELECT a.cv_error FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.key=?", (body["key"],)).fetchone()["cv_error"]
                edits, _ = cvedits.propose(prof, body["key"])
                return self.send(200, {"ok": True, "rebuilt": rebuilt, "cv_error": err, "edits": edits})
            if path == "/api/job/dead":
                with db.session(prof) as c:
                    try:
                        store.set_dead(c, body["key"], bool(body.get("dead", True)))
                    except KeyError:
                        return self.send(404, {"error": "unknown job"})
                    c.commit()
                if body.get("dead", True):
                    gen.drop_queued(prof, body["key"])  # a closed posting is not worth a CV: take it out of the queue if it has not started
                return self.send(200, {"ok": True})
            if path == "/api/targets/save":
                try:
                    targets_io.save(prof, body["data"])
                except (ValueError, TypeError) as e:
                    return self.send(200, {"ok": False, "error": str(e)})
                return self.send(200, {"ok": True, "targets": targets_io.load(prof), **targets_io.boards(prof)})
            if path == "/api/targets/plan":
                try:
                    return self.send(200, {"ok": True, "plan": targets_io.plan(prof, targets_io.clean(body["data"], targets_io.load(prof)))})
                except (ValueError, TypeError) as e:
                    return self.send(200, {"ok": False, "error": str(e)})
            if path == "/api/targets/probe":
                return self.send(200, targets_io.probe(prof, body["board"]))
            if path == "/api/targets/reapply":
                counts = targets_io.reapply(prof)
                pipeline.score_all(prof, log=lambda *_: None)
                return self.send(200, {"ok": True, "counts": counts})
            if path == "/api/profile/save":
                try:
                    saved = profile_io.save(prof, body["data"])
                except (ValueError, TypeError) as e:
                    return self.send(200, {"ok": False, "error": str(e)})
                res = pipeline.score_all(prof, redo=True, log=lambda *_: None)  # facts changed: re-score locally
                gen.resign(prof)  # a changed name flows into ready letters and emails
                return self.send(200, {"ok": True, "years": round(pipeline.rules.years_exp(saved), 1), "rescored": res["scored"]})
            if path == "/api/cv/job":
                ok = gen.set_cv(prof, body["key"], gdocs.build_job_cv)
                return self.send(200, {"ok": ok})
            if path == "/api/gen/retry":
                return self.send(200, {"ok": bool(gen.retry(prof, body["key"]))})
            if path == "/api/fetch/start":
                tid, created = fetch.enqueue(prof)
                return self.send(200, {"ok": True, "task": tid, "started": created})
            if path == "/api/fetch/cancel":
                return self.send(200, {"ok": fetch.cancel(prof)})
            if path == "/api/google/connect":
                return self.send(200, gdocs.start_connect(prof))
            if path == "/api/google/disconnect":
                gdocs.disconnect(prof)
                return self.send(200, {"ok": True})
            if path == "/api/cv/build":
                try:
                    return self.send(200, {"ok": True, **gdocs.build_domain_cv(prof, body["domain"], bool(body.get("dry_run")))})
                except Exception as e:  # show the reason in the UI
                    return self.send(200, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            return self.send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            return self.send(400, {"error": str(e)})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=cfg.port)
    ap.add_argument("--host", default=cfg.host)
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost"):
        print(f"WARNING: HOST={a.host}. The UI has no login and only accepts loopback Host headers; keep it on 127.0.0.1.")
    folders = lambda: [cfg.profiles_dir / n for n in list_profiles()]
    for p in folders():
        fetch.recover(p)
        gen.recover(p)
        with db.session(p) as c:  # duplicate score rows and stray HTML entities from older versions
            store.tidy(c)
            c.commit()
        backup.daily(p)
        if pipeline.backfill_contacts(p):  # recruiter addresses found in stored postings: scores use them
            pipeline.score_all(p, redo=True, log=lambda *_: None)
    stop = threading.Event()
    if cfg.keep_awake and sys.platform == "win32":
        import ctypes, time
        def awake():  # the flag lives as long as this thread keeps setting it
            while not stop.is_set():
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
                time.sleep(60)
        threading.Thread(target=awake, daemon=True).start()
    threading.Thread(target=fetch.worker, args=(folders, stop, lambda m: print(m, flush=True)), daemon=True).start()
    threading.Thread(target=gen.worker, args=(folders, stop, lambda m: print(m, flush=True), gdocs.build_job_cv), daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"{cfg.app_name} on http://{a.host}:{a.port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    stop.set()


if __name__ == "__main__":
    main()
