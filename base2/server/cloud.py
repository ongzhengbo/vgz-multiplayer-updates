"""Cloud save (added by the multiplayer build).

Every player gets a secret transfer code. The Info notice "Cloud save & transfer
code" opens a page (served by this server) that shows the code and lets the
player type the code of another device. Devices with the same code then keep
themselves in step:

- Each device remembers the time stamp of the cloud copy it last sent or loaded.
  A different stamp in the cloud means another device has saved since.
- When the game starts, comes back after a pause, or is about to upload, that
  stamp is checked first. If another device saved and nothing changed here, its
  save is loaded; the running game is then sent back to the title screen.
- If both changed, the one played last wins and the other is kept on the device;
  the page has a button to switch to it.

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
import sys
import threading
import time
import urllib.parse
import urllib.request
import zlib

DB = "https://vgz-saves-default-rtdb.asia-southeast1.firebasedatabase.app"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I
CODE_LEN = 16
INFO_ID = 990001
INTERVAL = 5  # seconds between looks at the save file (a phone stops the game soon after it is locked)
WAIT = 20  # seconds before trying again without internet
TIMEOUT = 15
START_TIMEOUT = 4  # the game waits for this check at every start
PAUSE = 30  # seconds without a request after which the cloud is checked again
RETRY = 300  # after a failed check, leave the player's requests alone this long
BACK_TO_TITLE = 82  # the game shows "Login has been detected on another device." and restarts at the title
KEPT = "user.before_sync.json"

_state_lock = threading.Lock()
_busy = threading.Lock()  # one check, upload or load at a time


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


_ssl = None


def _ctx():
    global _ssl
    if _ssl is None:
        import mp_update
        _ssl = mp_update._context()
    return _ssl


def _request(method, url, body=None, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json", "User-Agent": "vgz-offline"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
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


# ---- the save on this device ---------------------------------------------------
def _sha(save):
    return hashlib.sha256(json.dumps(save, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _local():
    """(save, time it was written, is it only the copy from the last launch)"""
    import handlers
    save = handlers._read_save(handlers.SAVE_PATH)
    if save:
        return save, os.path.getmtime(handlers.SAVE_PATH), False
    return handlers._read_save(handlers.BACKUP_PATH), 0, True


def _kept_path():
    import handlers
    return os.path.join(os.path.dirname(handlers.SAVE_PATH), KEPT)


def _keep(save, t, where):
    """Keep the save that lost, so the player can switch to it."""
    tmp = _kept_path() + ".tmp"
    json.dump({"t": int(t), "where": where, "save": save}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, _kept_path())


def _kept():
    try:
        k = json.load(open(_kept_path(), encoding="utf-8"))
        return k if "profile" in k["save"] else None
    except Exception:
        return None


def _use(save, code, t):
    """Make this the save on this device; t = its time stamp in the cloud."""
    import handlers
    save["mp_cloud_code"] = code
    handlers.write_save(save)
    _set_state(key=_key(code), t=t, sha=_sha(save), uploaded_mtime=os.path.getmtime(handlers.SAVE_PATH), error="")


# ---- sync ----------------------------------------------------------------------
def _server_lock():
    m = sys.modules.get("vgz_server") or sys.modules.get("__main__")
    return getattr(m, "LOCK", None) or threading.Lock()


def _stamp(code, timeout=TIMEOUT):
    """Time stamp of the cloud copy, without downloading the save."""
    return json.loads(_request("GET", _url(code).replace(".json", "/t.json"), timeout=timeout) or b"null")


def _upload(save, code, known):
    raw = json.dumps(save, ensure_ascii=False).encode("utf-8")
    t = max(int(time.time()), (known or 0) + 1)  # always a new stamp, even if a clock is wrong
    body = json.dumps({"t": t, "z": base64.b64encode(zlib.compress(raw, 9)).decode()}).encode()
    _request("PUT", _url(code), body)
    _set_state(key=_key(code), t=t, sha=_sha(save), uploaded_at=int(time.time()), size=len(body), error="")
    print("[cloud] save uploaded", flush=True)


def _sync(locked, timeout=TIMEOUT, upload=True):
    """Bring this device and the cloud in step. Call with _busy held; locked =
    the server lock is held too (or no request can come in yet); upload=False
    leaves uploads to the background thread, so a request never waits for one.
    Returns "same", "uploaded", "loaded" or None (nothing to sync)."""
    save, mtime, is_copy = _local()
    code = (save or {}).get("mp_cloud_code")
    if not code:
        return None
    st = _state()
    known = st.get("t") if st.get("key") == _key(code) else None
    sha = _sha(save)
    if is_copy:
        changed = False
    elif "sha" in st:
        changed = sha != st["sha"]
    else:  # first run of this version
        changed = mtime != st.get("uploaded_mtime")
    t = _stamp(code, timeout)
    if t is None:
        other_saved = False
    elif is_copy:  # the save itself is gone or damaged: the cloud copy is at least as new as that copy
        other_saved = True
    elif known is not None:
        other_saved = t != known
    else:  # first run of this version: compare the saves themselves
        other_saved = not changed or t > st.get("uploaded_at", 0)
    if not other_saved:
        if changed or t is None:
            if not upload:
                return "same"
            _upload(save, code, t)
            return "uploaded"
        if known is None or "sha" not in st:
            _set_state(key=_key(code), t=t, sha=sha)
        return "same"

    cloud_save, t = fetch(code)
    if not cloud_save or "profile" not in cloud_save:
        raise ValueError("unreadable cloud copy")
    if changed and mtime >= t:  # both changed, this device was played last
        if not upload:
            return "same"
        _keep(cloud_save, t, "other")
        _upload(save, code, t)
        _set_state(note="Both devices had changes. Kept this device's save, which was played last.", note_at=int(time.time()))
        return "uploaded"
    if _sha(cloud_save) == sha:
        _set_state(key=_key(code), t=t, sha=sha, error="")
        return "same"
    lock = threading.Lock() if locked else _server_lock()
    with lock:
        now, _, now_copy = _local()
        if now_copy != is_copy or _sha(now) != sha:
            return _later()  # played on while the cloud copy was downloading
        if changed or "sha" not in st:
            _keep(save, mtime or st.get("uploaded_at", 0), "this")
        _use(cloud_save, code, t)
        _set_state(note="Loaded the newer save from your other device.", note_at=int(time.time()))
    print("[cloud] loaded the newer save from another device", flush=True)
    return "loaded"


def _later():
    global _checked
    _checked = False
    return "same"


TITLE_APIS = ("GetDomain", "Launch", "Login")  # what the game asks first, on the title screen
_started = False
_checked = False  # has the cloud been checked since the game started or came back
_last_api = 0
_no_check_before = 0
_to_title = 0  # requests still to be answered with "back to the title screen"


class BackToTitle(Exception):
    pass


def _failed(e):
    _set_state(error=f"{type(e).__name__}: {e}"[:200])
    print(f"[cloud] sync failed ({type(e).__name__}: {e})", flush=True)


def _loop():
    global _checked, _to_title
    import handlers
    seen, wait = None, INTERVAL
    while True:
        time.sleep(wait)
        wait = INTERVAL
        try:
            now = os.path.getmtime(handlers.SAVE_PATH) if os.path.exists(handlers.SAVE_PATH) else None
            if _checked and now == seen:
                continue
            save, _, _ = _local()
            if save and (not _checked or _sha(save) != _state().get("sha")):
                with _busy:
                    _checked = True
                    if _sync(locked=False) == "loaded" and _last_api:
                        _to_title = 3
            seen = now
        except Exception as e:
            _checked, wait = False, WAIT
            _failed(e)


def start():
    """Called once, before the server answers its first request."""
    global _started, _checked
    if _started:
        return
    _started = True
    try:
        with _busy:
            print(f"[cloud] at start: {_sync(locked=True, timeout=START_TIMEOUT)}", flush=True)
            _checked = True
    except Exception as e:
        _failed(e)
    threading.Thread(target=_loop, name="cloud-save", daemon=True).start()


def before_api(api):
    """Called for every request, with the server lock held. After a pause (the
    phone was locked, the game was in the background) another device may have
    been played: load its save and send the game back to the title screen,
    because the game still shows the old one."""
    global _last_api, _no_check_before, _to_title
    now = time.time()
    paused = _last_api and not 0 <= now - _last_api < PAUSE
    _last_api = now
    if api in TITLE_APIS:
        _to_title = 0
    if paused and now >= _no_check_before and _busy.acquire(blocking=False):
        try:
            if _sync(locked=True, timeout=START_TIMEOUT, upload=False) == "loaded" and api not in TITLE_APIS:
                _to_title = 3
        except Exception as e:
            _no_check_before = now + RETRY
            _failed(e)
        finally:
            _busy.release()
    if _to_title:
        _to_title -= 1
        raise BackToTitle


# ---- restore -----------------------------------------------------------------
def fetch(code):
    data = json.loads(_request("GET", _url(code)) or b"null")
    if not data or "z" not in data:
        return None, None
    save = json.loads(zlib.decompress(base64.b64decode(data["z"])))
    return save, data.get("t")


def restore(code):
    import handlers
    global _to_title
    if not _busy.acquire(timeout=5):  # the loop may be waiting for the lock this request holds
        raise TimeoutError
    try:
        save, t = fetch(code)
        if not save or "profile" not in save:
            return None
        path = handlers.SAVE_PATH
        old, mtime, _ = _local()
        if old and old.get("mp_cloud_code") == code:  # same player: can be switched back on the page
            if _sha(old) != _sha(save):
                _keep(old, mtime, "this")
        elif os.path.exists(path):
            os.replace(path, os.path.join(os.path.dirname(path), "user.before_restore.json"))
        _use(save, code, t)
        _set_state(uploaded_at=int(time.time()), note="")
        _to_title = 3
        return save
    finally:
        _busy.release()


def switch_to_kept():
    """Swap the save in use with the kept one; the next sync uploads it."""
    global _to_title
    if not _busy.acquire(timeout=5):
        raise TimeoutError
    try:
        k = _kept()
        save, mtime, _ = _local()
        if not k or not save:
            return None
        import handlers
        _keep(save, mtime, "this")
        k["save"]["mp_cloud_code"] = save["mp_cloud_code"]
        handlers.write_save(k["save"])
        _set_state(sha="", note="Switched to the other save.", note_at=int(time.time()))
        _to_title = 3
        return k["save"]
    finally:
        _busy.release()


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


def _about(save):
    p, inv = save["profile"], save.get("inv") or {}
    return (f"It has {len(save.get('decks') or [])} decks, {len(inv.get('UserCardList') or {})} kinds of cards and "
            f"{p.get('PaidGem', 0) + p.get('FreeGem', 0)} gems.")


def handle_get(path, query):
    import handlers
    if path == "/cloudsave/pull":  # the player asks for the newest cloud save by hand
        back = "<a class='btn' href='/cloudsave'>Back</a>"
        mine, mtime, _ = _local()
        code = (mine or {}).get("mp_cloud_code")
        try:
            if code and query.get("confirm", [""])[0] == "1":
                if restore(code):
                    return 200, _page("<div class='box ok'>Loaded. Close this page, then fully close and reopen the "
                                      "game.</div>")
                code = None
            save, t = fetch(code) if code else (None, None)
        except Exception as e:
            return 200, _page(f"<div class='box bad'>Could not reach the cloud ({html.escape(type(e).__name__)}). "
                              f"Check the internet connection and try again.</div>{back}")
        if not save or "profile" not in save:
            return 200, _page(f"<div class='box bad'>There is no save in the cloud yet.</div>{back}")
        if _sha(save) == _sha(mine):
            return 200, _page(f"<div class='box ok'>This device already has the newest save, from {_when(t)}. "
                              f"{_about(save)}</div>{back}")
        return 200, _page(
            f"<div class='box'><b>In the cloud</b>: saved {_when(t)}. {_about(save)}<br><br><b>On this device</b>: "
            f"saved {_when(mtime)}. {_about(mine)}<br><br>The save on this device is kept, so you can switch back.<br>"
            "<a class='btn' href='/cloudsave/pull?confirm=1'>Load the cloud save</a></div>"
            "<a class='btn' href='/cloudsave'>Cancel</a>")
    if path == "/cloudsave/switch":
        k = _kept()
        if not k:
            return 200, _page("<div class='box bad'>There is no other save.</div><a class='btn' href='/cloudsave'>Back</a>")
        if query.get("confirm", [""])[0] == "1":
            try:
                done = switch_to_kept()
            except Exception:
                done = None
            if not done:
                return 200, _page("<div class='box bad'>Busy syncing, try again in a moment.</div>"
                                  "<a class='btn' href='/cloudsave'>Back</a>")
            return 200, _page("<div class='box ok'>Switched. Close this page, then fully close and reopen the game."
                              "</div>")
        return 200, _page(
            f"<div class='box'>Use the save from <b>{_when(k['t'])}</b> instead? {_about(k['save'])}<br><br>The save "
            "you have now is kept, so you can switch back.<br><a class='btn' href='/cloudsave/switch?confirm=1'>"
            "Use that save</a></div><a class='btn' href='/cloudsave'>Cancel</a>")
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
                                  "</b>. Close this page, then fully close and reopen the game.<br><br>From now on both "
                                  "devices keep themselves in step.</div>")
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
    if st.get("note"):
        status += f"<br>{_when(st.get('note_at'))}: {html.escape(st['note'])}"
    k = _kept()
    other = (f"<div class='box'>A save from <b>{_when(k['t'])}</b> was replaced by a newer one. {_about(k['save'])}<br>"
             "<a class='btn' href='/cloudsave/switch'>Use that save instead</a></div>") if k else ""
    return 200, _page(
        "<div class='box'>Your transfer code<div class='code'>" + pretty(code) + "</div>"
        f"<div class='d'>{status}<br>Your save is backed up automatically while you play. Keep this code "
        "private: anyone with it can load your save.</div></div>"
        "<div class='box'>The newest save loads by itself when the game starts. If something looks old, load it by hand:"
        "<br><a class='btn' href='/cloudsave/pull'>Load newest cloud save</a></div>"
        + other +
        "<div class='box'>Adding this device? Enter the code from your other device:"
        "<form action='/cloudsave/restore' method='get'><input name='code' placeholder='ABCD-EFGH-JKLM-NPQR' "
        "autocomplete='off'><br><button type='submit'>Find save</button></form>"
        "<div class='d'>You enter it only once. After that the newest save loads by itself when you open the game on "
        "either device. Play on one device at a time, with internet on.</div></div>")
