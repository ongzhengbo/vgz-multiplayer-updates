"""Cloud save (added by the multiplayer build).

Every player gets a secret transfer code. A background thread uploads the save
to Firebase whenever it changes; the Info notice "Cloud save & transfer code"
opens a page (served by this server) that shows the code and lets the player
type the code of another device to pull that save down.

The database only accepts reads and writes at saves/<key>, where <key> is a
hash of the code, so nobody can list saves or reach one without its code.
"""
import base64
import datetime
import hashlib
import html
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
import zlib

DB = "https://vgz-saves-default-rtdb.asia-southeast1.firebasedatabase.app"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I
CODE_LEN = 16
INFO_ID = 990001
INTERVAL = 20  # seconds between checks for a changed save
TIMEOUT = 15

_state_lock = threading.Lock()


def new_code():
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def pretty(code):
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def normalize(text):
    c = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    return c if len(c) == CODE_LEN and all(ch in ALPHABET for ch in c) else None


def _key(code):
    return hashlib.sha256(("vgz-cloud:" + code).encode()).hexdigest()[:40]


def _url(code):
    return f"{DB}/saves/{_key(code)}.json"


def _ctx():
    import mp_update
    return mp_update._context()


def _request(method, url, body=None):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json", "User-Agent": "vgz-offline"})
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=_ctx()) as r:
        return r.read()


# ---- state kept next to the save (last upload time and size) ----------------
def _state_path():
    import handlers
    return os.path.join(os.path.dirname(handlers.SAVE_PATH), "cloud_state.json")


def _state():
    try:
        return json.load(open(_state_path(), encoding="utf-8"))
    except Exception:
        return {}


def _set_state(**kw):
    with _state_lock:
        st = _state()
        st.update(kw)
        os.makedirs(os.path.dirname(_state_path()), exist_ok=True)
        json.dump(st, open(_state_path(), "w", encoding="utf-8"))


# ---- upload ------------------------------------------------------------------
def upload_now():
    import handlers
    path = handlers.SAVE_PATH
    if not os.path.exists(path):
        return False
    mtime = os.path.getmtime(path)
    raw = open(path, "rb").read()
    save = json.loads(raw)
    code = save.get("mp_cloud_code")
    if not code:
        return False
    body = json.dumps({"t": int(time.time()), "z": base64.b64encode(zlib.compress(raw, 9)).decode()}).encode()
    _request("PUT", _url(code), body)
    _set_state(uploaded_mtime=mtime, uploaded_at=int(time.time()), size=len(body), error="")
    return True


def _loop():
    while True:
        try:
            import handlers
            path = handlers.SAVE_PATH
            if os.path.exists(path) and os.path.getmtime(path) != _state().get("uploaded_mtime"):
                upload_now()
                print("[cloud] save uploaded", flush=True)
        except Exception as e:
            _set_state(error=f"{type(e).__name__}: {e}"[:200])
            print(f"[cloud] upload failed ({type(e).__name__}: {e})", flush=True)
        time.sleep(INTERVAL)


_started = False


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, name="cloud-save", daemon=True).start()


# ---- restore -----------------------------------------------------------------
def fetch(code):
    data = json.loads(_request("GET", _url(code)) or b"null")
    if not data or "z" not in data:
        return None, None
    save = json.loads(zlib.decompress(base64.b64decode(data["z"])))
    return save, data.get("t")


def restore(code):
    import handlers
    save, _ = fetch(code)
    if not save or "profile" not in save:
        return None
    path = handlers.SAVE_PATH
    if os.path.exists(path):
        os.replace(path, os.path.join(os.path.dirname(path), "user.before_restore.json"))
    save["mp_cloud_code"] = code
    handlers.write_save(save)
    _set_state(uploaded_mtime=os.path.getmtime(path), uploaded_at=int(time.time()))
    return save


# ---- in-game page --------------------------------------------------------------
def info_entry(host):
    now = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    return {"InfoId": INFO_ID, "Title": "Cloud save & transfer code", "InfoKind": 21,
            "StartDate": now, "EndDate": "2099-12-31T23:59:59", "ButtonType": 0, "ButtonImageUri": "",
            "HtmlUri": f"http://{host}/cloudsave", "Priority": 9998}


def add_info(result, host):
    lst = list(result.get("InformationList") or [])
    lst.insert(0, info_entry(host))
    return dict(result, InformationCount=len(lst), InformationList=lst)


CSS = """body{margin:0;font-family:sans-serif;background:#0d1b3d;color:#eef2ff;font-size:16px}
header{padding:14px 16px;background:#16306b}h1{font-size:20px;margin:0}
.box{margin:12px;padding:12px;border-radius:8px;background:#1d3a80}
.code{font-size:26px;font-weight:bold;letter-spacing:2px;color:#ffd75e;margin:8px 0}
.d{font-size:13px;color:#c9d3f5}.ok{background:#2f7d32}.bad{background:#8a2a2a}
input{font-size:20px;width:90%;padding:8px;text-transform:uppercase}
a.btn,button{display:inline-block;margin-top:10px;padding:10px 14px;border-radius:8px;border:0;
background:#ffd75e;color:#000;text-decoration:none;font-weight:bold;font-size:16px}"""


def _page(body):
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<style>{CSS}</style></head><body><header><h1>Cloud save</h1></header>{body}</body></html>")


def _when(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%d %b %Y %H:%M") if ts else "not yet"


def handle_get(path, query):
    import handlers
    if path == "/cloudsave/restore":
        code = normalize(query.get("code", [""])[0])
        if not code:
            return 200, _page("<div class='box bad'>That isn't a valid code. It has 16 letters and numbers, "
                              "like ABCD-EFGH-JKLM-NPQR.</div><a class='btn' href='/cloudsave'>Back</a>")
        try:
            if query.get("confirm", [""])[0] == "1":
                save = restore(code)
                if not save:
                    return 200, _page("<div class='box bad'>No save found for that code.</div>"
                                      "<a class='btn' href='/cloudsave'>Back</a>")
                return 200, _page(f"<div class='box ok'>Restored <b>{html.escape(save['profile'].get('Name') or '')}"
                                  "</b>. Close this page, then fully close and reopen the game.</div>")
            save, t = fetch(code)
        except Exception as e:
            return 200, _page(f"<div class='box bad'>Could not reach the cloud ({html.escape(type(e).__name__)}). "
                              "Check the internet connection.</div><a class='btn' href='/cloudsave'>Back</a>")
        if not save or "profile" not in save:
            return 200, _page("<div class='box bad'>No save found for that code.</div>"
                              "<a class='btn' href='/cloudsave'>Back</a>")
        p = save["profile"]
        return 200, _page(
            f"<div class='box'>Found <b>{html.escape(p.get('Name') or '(no name)')}</b>, Grade {p.get('Fg', 0)}, "
            f"saved {_when(t)}.<br><br>This <b>replaces the save on this device</b> (a copy is kept on the "
            f"device as a backup).<br><a class='btn' href='/cloudsave/restore?code={code}&confirm=1'>"
            "Replace this device's save</a></div><a class='btn' href='/cloudsave'>Cancel</a>")
    save = handlers.load_save()
    code = save.get("mp_cloud_code") or ""
    st = _state()
    status = (f"Last backed up: {_when(st.get('uploaded_at'))}" +
              (f"<br>Last try failed: {html.escape(st['error'])}" if st.get("error") else ""))
    return 200, _page(
        "<div class='box'>Your transfer code<div class='code'>" + pretty(code) + "</div>"
        f"<div class='d'>{status}<br>Your save is backed up automatically while you play. Keep this code "
        "private: anyone with it can load your save.</div></div>"
        "<div class='box'>Moving to this device? Enter the code from your other device:"
        "<form action='/cloudsave/restore' method='get'><input name='code' placeholder='ABCD-EFGH-JKLM-NPQR' "
        "autocomplete='off'><br><button type='submit'>Find save</button></form>"
        "<div class='d'>After moving, play on one device at a time: both back up to the same code.</div></div>")
