"""Gmail reader for reply tracking (read-only scope). Returns plain message dicts to core/mail.py.

Only headers (From, To, Subject) and Gmail's short snippet are requested: message bodies are never fetched."""
import datetime as dt, sys, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
import gdocs  # noqa: E402
from core import mail  # noqa: E402

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
MAX_MESSAGES = 600      # per sync: a personal inbox since your first application
_state = {}             # profile dir -> {"status": idle|running|done|error, "message": str, "result": dict}


def to_msg(raw):
    """One users.messages.get(format=metadata) response as the dict core/mail.py expects."""
    h = {x["name"].lower(): x["value"] for x in raw.get("payload", {}).get("headers", [])}
    ms = int(raw.get("internalDate", 0))
    return dict(id=raw["id"], thread=raw.get("threadId", ""), epoch=ms // 1000,
                date=dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="seconds"),
                direction="out" if "SENT" in raw.get("labelIds", []) else "in",
                **{"from": h.get("from", ""), "to": h.get("to", "")}, subject=h.get("subject", ""), snippet=raw.get("snippet", ""))


def service(prof):
    from googleapiclient.discovery import build
    creds = gdocs.credentials(prof)
    if creds is None:
        raise RuntimeError("Not connected to Google. Use 'Connect with Google' in Settings.")
    if GMAIL_SCOPE not in gdocs.granted(prof):
        raise RuntimeError("Gmail access was not granted. Click Reconnect with Google in Settings and tick the Gmail permission.")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def make_fetch(prof, svc=None):
    svc = svc or service(prof)

    def fetch(since):
        ids, token = [], None
        while len(ids) < MAX_MESSAGES:
            r = svc.users().messages().list(userId="me", q=f"after:{since}", maxResults=100, pageToken=token,
                                            includeSpamTrash=False).execute()
            ids += [m["id"] for m in r.get("messages", [])]
            token = r.get("nextPageToken")
            if not token:
                break
        for i in range(0, len(ids), 40):
            chunk, out = ids[i:i + 40], []

            def cb(_, resp, exc):
                if exc is None:
                    out.append(resp)
            b = svc.new_batch_http_request(callback=cb)
            for mid in chunk:
                b.add(svc.users().messages().get(userId="me", id=mid, format="metadata",
                                                 metadataHeaders=["From", "To", "Subject"],
                                                 fields="id,threadId,internalDate,snippet,labelIds,payload/headers"))
            b.execute()
            for raw in out:
                yield to_msg(raw)
    return fetch


def read_alerts(prof, board, days):
    """Full bodies of one board's job-alert mails from the last `days` days: [{"date": iso, "html": str}], newest first.
    Only the board's own alert sender address (core/alerts.SENDERS) is queried; nothing else in the mailbox is opened."""
    import base64
    from core import alerts
    svc = service(prof)
    sender = alerts.SENDERS[board]
    r = svc.users().messages().list(userId="me", q=f"from:{sender} newer_than:{int(days)}d", maxResults=30).execute()
    out = []
    for m in r.get("messages", []):
        full = svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
        html, stack = "", [full.get("payload", {})]
        while stack:
            p = stack.pop()
            if p.get("mimeType") == "text/html" and p.get("body", {}).get("data"):
                html = base64.urlsafe_b64decode(p["body"]["data"]).decode("utf-8", "replace")
                break
            stack += p.get("parts", []) or []
        ms = int(full.get("internalDate", 0))
        out.append(dict(date=dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="seconds"), html=html))
    return out


from core import sources as _sources  # noqa: E402
_sources.ALERT_READER = read_alerts  # the fetch lane reads alert mails through this when an alert board is switched on


def start_sync(prof):
    """Run a sync in a background thread (one at a time per profile); poll sync_status()."""
    key = str(prof)
    if _state.get(key, {}).get("status") == "running":
        return _state[key]
    _state[key] = {"status": "running", "message": "Reading your mailbox...", "result": None}

    def run():
        try:
            res = mail.sync(prof, make_fetch(prof))
            _state[key] = {"status": "done", "message": "", "result": res}
        except Exception as e:
            _state[key] = {"status": "error", "message": f"{type(e).__name__}: {str(e)[:200]}", "result": None}
    threading.Thread(target=run, daemon=True).start()
    return _state[key]


def sync_status(prof):
    return _state.get(str(prof), {"status": "idle", "message": "", "result": None})
