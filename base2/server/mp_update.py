"""Silent updates for the built-in server (added by the multiplayer build).

Runs once when the server starts, before any other server module is imported.
Reads manifest.json from the update repository; if its version is newer than
the one installed, downloads every listed file whose checksum differs, checks
it, and swaps it in. Any failure (no internet, GitHub down, a bad file) leaves
the installed files as they are and the game starts normally.
"""
import hashlib
import json
import os
import re
import ssl
import urllib.request

UPDATE_BASE = "https://raw.githubusercontent.com/ongzhengbo/vgz-multiplayer-updates/main/base2/"
# base2 = built on the 2026-12-24 offline release. Older installs read the repo's top folder.
VERSION_FILE = "mp_update_version.txt"
TIMEOUT = 5
ALLOWED_EXT = (".py", ".json")


def _context():
    ctx = ssl.create_default_context()
    android_ca = "/system/etc/security/cacerts"
    if os.path.isdir(android_ca):
        # The bundled Python has no CA list of its own, and Android names these
        # files with an older hash than OpenSSL's capath lookup expects, so
        # read every certificate in the folder directly.
        pems = []
        for name in os.listdir(android_ca):
            try:
                text = open(os.path.join(android_ca, name), encoding="ascii", errors="ignore").read()
            except OSError:
                continue
            pems += re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.S)
        if pems:
            ctx.load_verify_locations(cadata="\n".join(pems))
    return ctx


def _get(path, ctx):
    req = urllib.request.Request(UPDATE_BASE + path, headers={"User-Agent": "vgz-offline-updater"})
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
        return r.read()


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _local_version(here):
    try:
        return int(open(os.path.join(here, VERSION_FILE)).read().strip())
    except Exception:
        return 0


def run(here):
    """here: the server folder. Returns the version now installed."""
    root = os.path.dirname(here)
    have = _local_version(here)
    try:
        ctx = _context()
        manifest = json.loads(_get("manifest.json", ctx))
        want = int(manifest["version"])
        if want <= have:
            print(f"[update] up to date (v{have})", flush=True)
            return have
        staged = []
        for rel, sha in manifest["files"].items():
            parts = rel.split("/")
            if parts[0] != "server" or ".." in parts or not rel.endswith(ALLOWED_EXT):
                raise ValueError("refusing path " + rel)
            dest = os.path.join(root, *parts)
            if os.path.exists(dest) and _sha(open(dest, "rb").read()) == sha:
                continue
            body = _get(rel, ctx)
            if _sha(body) != sha:
                raise ValueError("checksum mismatch for " + rel)
            staged.append((dest, body))
        for dest, body in staged:  # everything downloaded and checked: swap in
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".mp_new"
            open(tmp, "wb").write(body)
            os.replace(tmp, dest)
        open(os.path.join(here, VERSION_FILE), "w").write(str(want))
        print(f"[update] v{have} -> v{want}: {len(staged)} file(s) updated", flush=True)
        return want
    except Exception as e:
        print(f"[update] skipped ({type(e).__name__}: {e})", flush=True)
        return have
