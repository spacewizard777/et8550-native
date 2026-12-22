#!/usr/bin/env python3
"""et8550-relay: print from a phone through et8550-native.

A tiny stdlib-only web app. The phone uploads a photo from a browser form; the
server renders it with `et8550-native --dry-run --preview` (shadow lift, 720 dpi,
job verification), shows the proof, and only sends the verified job to the
printer when you press Print.

Designed to sit behind `tailscale serve` on a loopback port:

    phone (Safari) --HTTPS/tailnet--> tailscale serve --> 127.0.0.1:8114 --> lp -o raw

Environment:
    RELAY_BIND          listen address            (default 127.0.0.1; keep it loopback)
    RELAY_PORT          listen port               (default 8114)
    RELAY_ALLOW_LOGINS  comma-separated Tailscale logins allowed to print
                        (Tailscale-User-Login header set by `tailscale serve`).
                        Empty = any tailnet user that tailscale serve identifies.
    RELAY_DIR           spool directory           (default ~/.local/state/et8550-relay)
    RELAY_MAX_MB        upload limit in MB        (default 80)
    ET8550_NATIVE       path to et8550-native     (default: ../et8550-native next to this file)
    ET8550_QUEUE        CUPS queue for raw jobs   (default EPSON-ET-8550-escpr2)
"""
from __future__ import annotations

import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
NATIVE = os.environ.get("ET8550_NATIVE", str(HERE.parent / "et8550-native"))
QUEUE = os.environ.get("ET8550_QUEUE", "EPSON-ET-8550-escpr2")
SPOOL = Path(os.environ.get("RELAY_DIR", Path.home() / ".local/state/et8550-relay"))
MAX_BYTES = int(float(os.environ.get("RELAY_MAX_MB", "80")) * 1024 * 1024)
ALLOW = {s.strip().lower() for s in os.environ.get("RELAY_ALLOW_LOGINS", "").split(",") if s.strip()}
JOB_TTL = 24 * 3600
RENDER_TIMEOUT = 300

# Whitelisted form values -> et8550-native arguments. Anything else is rejected.
PAPERS = {
    "pgpp": "Epson Premium Photo Paper Glossy",
    "ultra": "Epson Ultra Premium Glossy",
    "semigloss": "Epson Premium Semi-gloss",
    "luster": "Epson Premium Luster",
    "matte": "Epson Premium Matte",
    "velvet": "Epson Velvet Fine Art",
    "hotpress": "Epson Hot Press Bright",
    "hotpressnat": "Epson Hot Press Natural",
    "glossy": "Epson Photo Paper Glossy",
}
SIZES = ["4x6", "5x7", "8x10", "letter", "a4", "13x19", "3.5x5", "4x7", "a5", "a6", "postcard"]
CHOICES = {
    "paper": list(PAPERS),
    "size": SIZES,
    "quality": ["best", "high", "standard"],
    "mode": ["auto", "color", "bw", "icc"],
    "shadows": ["0", "0.5", "1", "1.5", "2"],
    "lift": ["1.00", "1.05", "1.10", "1.15"],
    "fit": ["fill", "contain"],
    "source": ["default", "cassette1", "cassette2", "rear"],
}
DEFAULTS = {"paper": "pgpp", "size": "4x6", "quality": "best", "mode": "auto", "shadows": "1",
            "lift": "1.00", "fit": "fill", "source": "default", "copies": "1", "borderless": ""}

RENDER_LOCK = threading.Lock()   # one render at a time: the RHV2 encoder is CPU-bound
SEND_LOCK = threading.Lock()


class BadRequest(Exception):
    pass


# ---------------------------------------------------------------- pure helpers (unit-tested)

def parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    """Return (fields, files). files maps name -> (filename, data)."""
    if not content_type.lower().startswith("multipart/form-data"):
        raise BadRequest("expected multipart/form-data")
    head = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
    msg = BytesParser(policy=policy.HTTP).parsebytes(head + body)
    if not msg.is_multipart():
        raise BadRequest("malformed multipart body")
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        data = part.get_payload(decode=True) or b""
        fname = part.get_filename()
        if fname is not None:
            files[name] = (fname, data)
        else:
            fields[name] = data.decode("utf-8", "replace").strip()
    return fields, files


def validate(fields: dict[str, str]) -> dict[str, str]:
    """Merge defaults and reject anything outside the whitelist."""
    opts = dict(DEFAULTS)
    opts.update({k: v for k, v in fields.items() if k in DEFAULTS})
    for key, allowed in CHOICES.items():
        if opts[key] not in allowed:
            raise BadRequest(f"bad {key}: {opts[key]!r}")
    if not re.fullmatch(r"[1-9]|10", opts["copies"]):
        raise BadRequest("copies must be 1-10")
    opts["borderless"] = "1" if opts["borderless"] in ("1", "on", "true", "yes") else ""
    if opts["mode"] == "color" and opts["paper"] in ("hotpress", "hotpressnat", "velvet"):
        pass  # allowed; Vivid on fine-art media is the user's call
    return opts


def native_args(src: Path, opts: dict[str, str]) -> list[str]:
    a = [NATIVE, str(src), "--paper", opts["paper"], "--size", opts["size"], "--quality", opts["quality"],
         "--mode", opts["mode"], "--shadows", opts["shadows"], "--lift", opts["lift"], "--fit", opts["fit"],
         "--dry-run", "--preview"]
    if opts["borderless"]:
        a.append("--borderless")
    if opts["source"] != "default":
        a += ["--source", opts["source"]]
    return a


def parse_native_output(out: str) -> dict[str, str]:
    """Pull the job path, proof path and summary out of et8550-native's stdout."""
    job = re.search(r"^Job\s+:\s+(\S+\.prn)", out, re.M)
    proof = re.search(r"^preview:\s+(\S+\.jpg)", out, re.M)
    verified = re.search(r"^verified:.*$", out, re.M)
    if not (job and proof and verified):
        raise RuntimeError("et8550-native did not report a verified job")
    summary = "\n".join(l for l in out.splitlines()
                        if re.match(r"^(auto:|verified:|File|Paper|Size|Colour|Source|Copies)", l))
    return {"job": job.group(1), "proof": proof.group(1), "summary": summary}


def safe_ext(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else ".img"


# ---------------------------------------------------------------- job store

def job_dir(jid: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", jid):
        raise BadRequest("bad job id")
    d = SPOOL / jid
    if not d.is_dir():
        raise BadRequest("job not found or expired")
    return d


def prune() -> None:
    now = time.time()
    for d in SPOOL.glob("*"):
        try:
            if d.is_dir() and now - d.stat().st_mtime > JOB_TTL:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def thumb(src: Path, out: Path) -> None:
    subprocess.run(["magick", f"{src}[0]", "-auto-orient", "-resize", "1200x1200", "-quality", "88", str(out)],
                   capture_output=True, timeout=120)


def stage(upload_name: str, data: bytes) -> str:
    """Store an upload (from the share-sheet Shortcut) until the form picks paper and size."""
    sid = secrets.token_urlsafe(18)
    d = SPOOL / sid
    d.mkdir(parents=True)
    src = d / ("photo" + safe_ext(upload_name))
    src.write_bytes(data)
    thumb(src, d / "original.jpg")
    if not (d / "original.jpg").is_file():
        shutil.rmtree(d, ignore_errors=True)
        raise BadRequest("not an image this server can read")
    (d / "meta.json").write_text(json.dumps({"staged": True, "upload": upload_name, "photo": src.name,
                                             "created": time.time()}))
    return sid


def staged_photo(sid: str) -> tuple[str, bytes]:
    d = job_dir(sid)
    meta = json.loads((d / "meta.json").read_text())
    if not meta.get("staged"):
        raise BadRequest("not a staged upload")
    return meta["upload"], (d / meta["photo"]).read_bytes()


def render(upload_name: str, data: bytes, opts: dict[str, str]) -> str:
    jid = secrets.token_urlsafe(18)
    d = SPOOL / jid
    d.mkdir(parents=True)
    src = d / ("photo" + safe_ext(upload_name))
    src.write_bytes(data)
    env = dict(os.environ, ET8550_OUTDIR=str(d), ET8550_QUEUE=QUEUE)
    env.pop("DISPLAY", None); env.pop("WAYLAND_DISPLAY", None)   # never pop a viewer
    with RENDER_LOCK:
        p = subprocess.run(native_args(src, opts), env=env, capture_output=True, text=True,
                           timeout=RENDER_TIMEOUT, stdin=subprocess.DEVNULL)
        if p.returncode != 0:
            shutil.rmtree(d, ignore_errors=True)
            raise RuntimeError((p.stderr or p.stdout).strip()[-800:] or "render failed")
        info = parse_native_output(p.stdout)
        # Before/after thumbnails: the original next to the shadow-lifted proof.
        thumb(src, d / "original.jpg")
    meta = {"opts": opts, "upload": upload_name, "created": time.time(), "sent": False, **info}
    (d / "meta.json").write_text(json.dumps(meta))
    return jid


def send(jid: str) -> str:
    d = job_dir(jid)
    with SEND_LOCK:
        meta = json.loads((d / "meta.json").read_text())
        if meta["sent"]:
            raise BadRequest("this job was already sent; upload again to reprint")
        job = Path(meta["job"]).resolve()
        if d.resolve() not in job.parents or not job.is_file():
            raise RuntimeError("job file missing")
        outs = []
        for _ in range(int(meta["opts"]["copies"])):
            p = subprocess.run(["lp", "-d", QUEUE, "-o", "raw", "-t", job.stem, str(job)],
                               capture_output=True, text=True, timeout=120)
            if p.returncode != 0:
                raise RuntimeError(p.stderr.strip() or "lp failed")
            outs.append(p.stdout.strip())
        meta["sent"] = True
        meta["sent_at"] = time.time()
        (d / "meta.json").write_text(json.dumps(meta))
        for f in d.glob("*.tif"):      # rasters are large; keep the .prn for a day
            f.unlink(missing_ok=True)
        return "\n".join(outs)


# ---------------------------------------------------------------- HTML

CSS = """
:root{color-scheme:light dark;--bg:#111;--fg:#eee;--mut:#999;--acc:#e0a040;--card:#1c1c1c;--bd:#333}
@media (prefers-color-scheme:light){:root{--bg:#f6f4ef;--fg:#222;--mut:#666;--card:#fff;--bd:#ddd;--acc:#b06d00}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.4 -apple-system,system-ui,sans-serif}
main{max-width:640px;margin:0 auto;padding:16px 16px 48px}h1{font-size:1.3rem;margin:.2em 0 .1em}
p.sub{color:var(--mut);margin:0 0 1em;font-size:.9rem}
form,.card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:14px;margin:12px 0}
label{display:block;font-size:.8rem;color:var(--mut);margin:10px 0 4px;text-transform:uppercase;letter-spacing:.04em}
select,input[type=number],input[type=file]{width:100%;font-size:1rem;padding:10px;border-radius:10px;border:1px solid var(--bd);background:var(--bg);color:var(--fg)}
.row{display:grid;grid-template-columns:1fr 1fr;gap:10px}.chk{display:flex;gap:8px;align-items:center;margin-top:12px;font-size:1rem}
button{width:100%;margin-top:16px;padding:14px;font-size:1.05rem;font-weight:600;border:0;border-radius:12px;background:var(--acc);color:#111}
button.ghost{background:transparent;color:var(--fg);border:1px solid var(--bd)}
pre{white-space:pre-wrap;font-size:.8rem;color:var(--mut);margin:0}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:8px}.pair figure{margin:0}.pair img{width:100%;border-radius:8px;display:block}
figcaption{font-size:.75rem;color:var(--mut);text-align:center;margin-top:4px}
.err{border-color:#c44}.ok{border-color:#4a4}#busy{display:none;color:var(--mut);text-align:center;margin-top:12px}
"""


def page(title: str, body: str) -> bytes:
    return (f"<!doctype html><html><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=apple-mobile-web-app-capable content=yes><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body><main>{body}</main></body></html>").encode()


def select(name: str, options: list[tuple[str, str]], default: str) -> str:
    opts = "".join(f"<option value='{html.escape(v)}'{' selected' if v == default else ''}>{html.escape(t)}</option>"
                   for v, t in options)
    return f"<select name={name} id={name}>{opts}</select>"


def form_page(staged: str | None = None) -> bytes:
    if staged:
        photo = (f"<label>Photo</label><img src='img/{staged}/original.jpg' alt=photo style='width:100%;border-radius:8px'>"
                 f"<input type=hidden name=staged value='{staged}'>")
    else:
        photo = "<label for=photo>Photo</label><input type=file name=photo id=photo accept=\"image/*\" required>"
    body = f"""
<h1>ET-8550 photo print</h1>
<p class=sub>Rendered on athanor by et8550-native: 720 dpi, shadow lift, verified job. You'll see a proof before anything prints.</p>
<form method=post action=proof enctype=multipart/form-data onsubmit="document.getElementById('busy').style.display='block';this.querySelector('button').disabled=true">
{photo}
<div class=row>
 <div><label for=paper>Paper loaded</label>{select('paper', list(PAPERS.items()), DEFAULTS['paper'])}</div>
 <div><label for=size>Size</label>{select('size', [(s, s) for s in SIZES], DEFAULTS['size'])}</div>
</div>
<div class=chk><input type=checkbox name=borderless id=borderless value=1><label for=borderless style="margin:0;text-transform:none;font-size:1rem;color:var(--fg)">Borderless</label></div>
<div class=row>
 <div><label for=shadows>Shadow lift</label>{select('shadows', [('0','None'),('0.5','Light'),('1','Medium'),('1.5','Strong'),('2','Max')], DEFAULTS['shadows'])}</div>
 <div><label for=lift>Brightness</label>{select('lift', [('1.00','None'),('1.05','Slight'),('1.10','Moderate'),('1.15','Strong')], DEFAULTS['lift'])}</div>
</div>
<div class=row>
 <div><label for=mode>Colour</label>{select('mode', [('auto','Auto (detect B&W)'),('color','Colour (Vivid)'),('bw','B&W (paper ICC)'),('icc','ICC, printer colour off')], DEFAULTS['mode'])}</div>
 <div><label for=fit>Framing</label>{select('fit', [('fill','Fill (crop)'),('contain','Whole image')], DEFAULTS['fit'])}</div>
</div>
<div class=row>
 <div><label for=source>Tray</label>{select('source', [('default','Default for size'),('cassette1','Cassette 1 (photo)'),('cassette2','Cassette 2 (main)'),('rear','Rear feed')], DEFAULTS['source'])}</div>
 <div><label for=quality>Quality</label>{select('quality', [('best','Best'),('high','High'),('standard','Standard')], DEFAULTS['quality'])}</div>
</div>
<label for=copies>Copies</label><input type=number name=copies id=copies min=1 max=10 value=1>
<button type=submit>Make proof</button>
<div id=busy>Rendering at 720 dpi... about 15-40 s</div>
</form>"""
    return page("ET-8550 print", body)


def proof_page(jid: str, meta: dict) -> bytes:
    o = meta["opts"]
    paper = PAPERS[o["paper"]]
    tray = {"default": "the default tray", "cassette1": "Cassette 1", "cassette2": "Cassette 2", "rear": "the rear feed"}[o["source"]]
    body = f"""
<h1>Proof</h1>
<div class=card><div class=pair>
 <figure><img src='img/{jid}/original.jpg' alt=original><figcaption>Original</figcaption></figure>
 <figure><img src='img/{jid}/proof.jpg' alt=proof><figcaption>What prints (shadow lift {html.escape(o['shadows'])})</figcaption></figure>
</div></div>
<div class=card><pre>{html.escape(meta['summary'])}</pre></div>
<form method=post action='print/{jid}' onsubmit="this.querySelector('button').disabled=true">
<p style=margin:0>Loaded: <b>{html.escape(paper)}</b>, {html.escape(o['size'])}{' borderless' if o['borderless'] else ''}, in {tray}?</p>
<button type=submit>Print {o['copies']} {'copy' if o['copies']=='1' else 'copies'}</button>
</form>
<a href='./'><button class=ghost type=button>Start over</button></a>"""
    return page("Proof", body)


def msg_page(title: str, text: str, ok: bool) -> bytes:
    return page(title, f"<h1>{html.escape(title)}</h1><div class='card {'ok' if ok else 'err'}'><pre>{html.escape(text)}</pre></div>"
                       f"<a href='../'><button class=ghost type=button>Print another</button></a>")


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "et8550-relay"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.headers.get("Tailscale-User-Login", "-"), fmt % args))

    def _auth(self) -> bool:
        login = (self.headers.get("Tailscale-User-Login") or "").lower()
        if not login or (ALLOW and login not in ALLOW):
            self._send(403, page("Forbidden", "<h1>Forbidden</h1><p>Open this through the tailnet (tailscale serve) as an allowed user.</p>"))
            return False
        return True

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def _route(self) -> str:
        # tailscale serve may mount us under a prefix; work on the last path segments only
        return self.path.split("?", 1)[0]

    def do_GET(self):
        if not self._auth():
            return
        path = self._route()
        m = re.search(r"/img/([A-Za-z0-9_-]+)/(original|proof)\.jpg$", path)
        try:
            if m:
                d = job_dir(m.group(1))
                f = d / "original.jpg" if m.group(2) == "original" else Path(json.loads((d / "meta.json").read_text())["proof"])
                if d.resolve() not in f.resolve().parents or not f.is_file():
                    raise BadRequest("image missing")
                return self._send(200, f.read_bytes(), "image/jpeg")
            if path.endswith("/"):
                q = self.path.partition("?")[2]
                m2 = re.fullmatch(r"staged=([A-Za-z0-9_-]{16,64})", q)
                if m2:
                    job_dir(m2.group(1))
                    return self._send(200, form_page(m2.group(1)))
                return self._send(200, form_page())
            if path.endswith("/healthz"):
                return self._send(200, b"ok\n", "text/plain")
            return self._send(404, page("Not found", "<h1>Not found</h1>"))
        except BadRequest as e:
            return self._send(404, msg_page("Not found", str(e), False))

    def do_POST(self):
        if not self._auth():
            return
        path = self._route()
        try:
            if path.endswith("/proof"):
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BYTES:
                    raise BadRequest(f"upload must be 1 byte to {MAX_BYTES // 1048576} MB")
                body = self.rfile.read(n)
                fields, files = parse_multipart(self.headers.get("Content-Type", ""), body)
                if fields.get("staged"):
                    name, data = staged_photo(fields["staged"])
                elif "photo" in files and files["photo"][1]:
                    name, data = files["photo"]
                else:
                    raise BadRequest("no photo attached")
                opts = validate(fields)
                prune()
                jid = render(name, data, opts)
                meta = json.loads((SPOOL / jid / "meta.json").read_text())
                return self._send(200, proof_page(jid, meta))
            if path.endswith("/api/upload"):
                # iOS Shortcut "Get Contents of URL": Form body (field photo) or the raw file as the body.
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BYTES:
                    raise BadRequest(f"upload must be 1 byte to {MAX_BYTES // 1048576} MB")
                body = self.rfile.read(n)
                ctype = self.headers.get("Content-Type", "")
                if ctype.lower().startswith("multipart/form-data"):
                    _, files = parse_multipart(ctype, body)
                    if not files:
                        raise BadRequest("no file in form")
                    name, data = files.get("photo") or next(iter(files.values()))
                else:
                    name, data = "shared" + {"image/heic": ".heic", "image/png": ".png"}.get(ctype.split(";")[0].lower(), ".jpg"), body
                prune()
                sid = stage(name, data)
                host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost"
                base = path[: -len("api/upload")]
                url = f"https://{host}{base}?staged={sid}"
                return self._send(200, json.dumps({"url": url}).encode(), "application/json")
            m = re.search(r"/print/([A-Za-z0-9_-]+)$", path)
            if m:
                out = send(m.group(1))
                return self._send(200, msg_page("Sent", out + "\n\nCUPS accepted the job. Paper out is yours to confirm.", True))
            return self._send(404, page("Not found", "<h1>Not found</h1>"))
        except BadRequest as e:
            return self._send(400, msg_page("Not printed", str(e), False))
        except subprocess.TimeoutExpired:
            return self._send(504, msg_page("Not printed", "render timed out", False))
        except Exception as e:  # noqa: BLE001 - report, never crash the server
            return self._send(500, msg_page("Not printed", str(e), False))


def main() -> None:
    SPOOL.mkdir(parents=True, exist_ok=True)
    os.chmod(SPOOL, 0o700)
    bind = os.environ.get("RELAY_BIND", "127.0.0.1")
    port = int(os.environ.get("RELAY_PORT", "8114"))
    if not Path(NATIVE).is_file():
        sys.exit(f"et8550-native not found at {NATIVE}")
    srv = ThreadingHTTPServer((bind, port), Handler)
    print(f"et8550-relay on http://{bind}:{port}  queue={QUEUE}  allow={sorted(ALLOW) or 'any tailnet user'}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
