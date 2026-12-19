"""FitPack app: a small window in the browser, served only to this computer.

Drop a zip, a folder or some files; get back one PDF any AI can read.
Run with:  python -m fitpack.app [--out FOLDER] [--port 8765] [--no-browser]
"""

from __future__ import annotations

import argparse
import json
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, pipeline
from .desktop import reveal

STATE_DIR = Path.home() / ".fitpack"
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


def _safe_rel(rel: str) -> Path | None:
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return Path(*parts)


def _run_job(job_id: str, out_root: Path) -> None:
    job = JOBS[job_id]
    upload: Path = job["upload"]
    try:
        items = [p for p in upload.iterdir()]
        source = items[0] if len(items) == 1 else upload
        name = items[0].name if len(items) == 1 else job["label"]

        def progress(stage, done, current):
            with LOCK:
                job.update(stage=stage, done=done, current=current)

        secs = set(job["sections"]) if job.get("sections") else None
        batch = pipeline.process(source, out_root, on_progress=progress, name=name, sections=secs,
                                 variant="sections" if secs and job.get("refilter") else "")
        with LOCK:
            job.update(
                state="done",
                folder=str(batch.folder),
                bundles=[str(p) for p in batch.bundles],
                readable=len(batch.readable),
                unreadable=[{"name": e.name.split("/", 1)[-1], "why": e.detail} for e in batch.unreadable],
                total=len([e for e in batch.entries if e.status != "unpacked"]),
                sheet=str(batch.sheets[0]) if batch.sheets else None,
                size=sum(Path(p).stat().st_size for p in batch.bundles),
                papers=sum(1 for e in batch.entries if e.paper),
                out_root=str(out_root),
                used_sections=sorted(secs) if secs else [],
                sizes=[Path(p).stat().st_size for p in batch.bundles],
            )
    except Exception as exc:  # show the error in the window instead of dying
        with LOCK:
            job.update(state="error", error=f"{type(exc).__name__}: {exc}")
    # the upload is kept until the next pack, so "keep only some sections" can re-run quickly


class Handler(BaseHTTPRequestHandler):
    server_version = "FitPack"

    def log_message(self, *args):  # keep the terminal quiet
        pass

    # -- helpers
    def _ok_token(self) -> bool:
        return self.headers.get("X-FitPack-Token") == self.server.token

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    # -- routes
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path == "/ping":
            return self._json({"app": "fitpack", "version": __version__})
        if url.path == "/":
            if query.get("t", [""])[0] != self.server.token:
                return self._send(403, b"Open FitPack from its app icon.", "text/plain")
            return self._send(200, PAGE.replace("__TOKEN__", self.server.token).replace("__VERSION__", __version__).encode("utf-8"),
                              "text/html; charset=utf-8")
        if url.path.startswith("/api/job/"):
            if query.get("t", [""])[0] != self.server.token:
                return self._send(403, b"")
            job_id = url.path.rsplit("/", 1)[-1]
            with LOCK:
                job = {k: v for k, v in JOBS.get(job_id, {}).items() if k != "upload"}
            return self._json(job or {"state": "missing"})
        if url.path.startswith("/file/"):
            if query.get("t", [""])[0] != self.server.token:
                return self._send(403, b"")
            path = Path(urllib.parse.unquote(query.get("p", [""])[0]))
            if not self._inside_out(path) or not path.is_file():
                return self._send(404, b"")
            ctype = {".pdf": "application/pdf", ".md": "text/plain; charset=utf-8"}.get(path.suffix, "image/jpeg")
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if query.get("dl"):
                self.send_header("Content-Disposition",
                                 "attachment; filename*=UTF-8''" + urllib.parse.quote(path.name))
            self.end_headers()
            self.wfile.write(data)
            return
        return self._send(404, b"")

    def _inside_out(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.server.out_root.resolve())
            return True
        except ValueError:
            return False

    def do_PUT(self):
        # /api/upload/<job>/<relative path>  — one file per request, raw body
        if not self._ok_token():
            return self._send(403, b"")
        parts = urllib.parse.unquote(urllib.parse.urlparse(self.path).path).split("/", 4)
        if len(parts) < 5 or parts[2] != "upload":
            return self._send(404, b"")
        job_id, rel = parts[3], _safe_rel(parts[4])
        with LOCK:
            job = JOBS.get(job_id)
        if job is None or rel is None or job["state"] != "uploading":
            return self._send(400, b"")
        target = job["upload"] / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        remaining = int(self.headers.get("Content-Length", "0"))
        with open(target, "wb") as fh:
            while remaining > 0:
                chunk = self.rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                remaining -= len(chunk)
        return self._json({"ok": True})

    def do_POST(self):
        if not self._ok_token():
            return self._send(403, b"")
        path = urllib.parse.urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        if path == "/api/new":
            with LOCK:
                for old in JOBS.values():
                    if old.get("upload") and old["state"] in ("done", "error"):
                        shutil.rmtree(old["upload"], ignore_errors=True)
                        old["upload"] = None
            job_id = secrets.token_hex(6)
            label = str(body.get("label") or "Dropped files")[:80]
            from .sections import SECTIONS
            secs = [k for k in (body.get("sections") or []) if k in SECTIONS] or None
            with LOCK:
                JOBS[job_id] = {"state": "uploading", "label": label,
                                "upload": Path(tempfile.mkdtemp(prefix="fitpack-up-")),
                                "stage": "uploading", "done": 0, "current": "", "sections": secs}
            return self._json({"id": job_id})
        if path.startswith("/api/start/"):
            job_id = path.rsplit("/", 1)[-1]
            with LOCK:
                job = JOBS.get(job_id)
                if not job or job["state"] != "uploading":
                    return self._send(400, b"")
                job["state"] = "working"
            threading.Thread(target=_run_job, args=(job_id, self.server.out_root), daemon=True).start()
            return self._json({"ok": True})
        if path.startswith("/api/refilter/"):
            from .sections import SECTIONS
            old_id = path.rsplit("/", 1)[-1]
            secs = [k for k in (body.get("sections") or []) if k in SECTIONS]
            with LOCK:
                old = JOBS.get(old_id)
                if not old or not old.get("upload") or not Path(old["upload"]).exists() or not secs:
                    return self._send(400, b"")
                job_id = secrets.token_hex(6)
                JOBS[job_id] = {"state": "working", "label": old["label"], "upload": old["upload"],
                                "stage": "reading", "done": 0, "current": "", "sections": secs, "refilter": True}
                old["upload"] = None
            threading.Thread(target=_run_job, args=(job_id, self.server.out_root), daemon=True).start()
            return self._json({"id": job_id})
        if path == "/api/quit":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path == "/api/reveal":
            target = Path(body.get("path", ""))
            if self._inside_out(target) and target.exists():
                reveal(target)
            return self._json({"ok": True})
        return self._send(404, b"")


def _running_version(port: int) -> str | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1) as r:
            data = json.loads(r.read())
            return data.get("version", "?") if data.get("app") == "fitpack" else None
    except Exception:
        return None


def _existing(port: int) -> bool:
    return _running_version(port) is not None


def _stop_old(port: int, token: str) -> None:
    """An older FitPack is still running in the background: ask it to quit so this version starts."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", method="POST",
                                     headers={"X-FitPack-Token": token})
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        return                          # too old to be asked to quit
    for _ in range(20):
        if not _existing(port):
            return
        time.sleep(0.25)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="fitpack-app")
    parser.add_argument("--out", default=str(Path.home() / "FitPack Output"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    STATE_DIR.mkdir(exist_ok=True)
    token_file = STATE_DIR / "app-token"
    if not token_file.exists():
        token_file.write_text(secrets.token_urlsafe(16))
    token = token_file.read_text().strip()
    url = f"http://127.0.0.1:{args.port}/?t={token}"

    running = _running_version(args.port)
    if running and running != __version__ and not args.serve:
        _stop_old(args.port, token)    # replace an older version that is still running
        # Very old versions have no way to be asked to quit: run beside them on the next free port.
        while _running_version(args.port) not in (None, __version__):
            args.port += 1
        url = f"http://127.0.0.1:{args.port}/?t={token}"
    if _existing(args.port):           # already running: just bring the window up
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    # A Mac .app is only started once by the system, so a second double-click would do
    # nothing. Instead the app starts the server in the background and quits at once:
    # every double-click then runs this launcher again and simply opens the window.
    if getattr(sys, "frozen", False) and sys.platform == "darwin" and not args.serve:
        subprocess.Popen([sys.executable, "--serve", "--port", str(args.port), "--out", args.out]
                         + (["--no-browser"] if args.no_browser else []),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(60):
            if _existing(args.port):
                break
            time.sleep(0.25)
        return 0

    out_root = Path(args.out).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)   # this computer only
    server.token, server.out_root = token, out_root
    print(f"FitPack is running: {url}")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FitPack</title>
<style>
  :root{--ink:#1d1d1f;--sub:#6e6e73;--line:#d2d2d7;--bg:#f5f5f7;--card:#fff;--accent:#0a66ff;--good:#1a7f37;--warn:#b25000}
  @media (prefers-color-scheme:dark){:root{--ink:#f5f5f7;--sub:#a1a1a6;--line:#3a3a3c;--bg:#1c1c1e;--card:#2c2c2e;--accent:#4c8dff;--good:#4cc36b;--warn:#ff9f43}}
  *{box-sizing:border-box}
  body{margin:0;font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;background:var(--bg);color:var(--ink);
       min-height:100vh;display:flex;flex-direction:column;align-items:center;padding:48px 20px}
  header{width:100%;max-width:620px;display:flex;align-items:baseline;gap:10px;margin-bottom:20px}
  h1{font-size:22px;margin:0;letter-spacing:-.01em}
  header span{color:var(--sub)}
  .card{width:100%;max-width:620px;background:var(--card);border-radius:18px;box-shadow:0 1px 3px rgba(0,0,0,.08);padding:28px}
  #drop{border:2px dashed var(--line);border-radius:14px;padding:56px 20px;text-align:center;cursor:pointer;transition:.15s}
  #drop.over{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 8%,transparent)}
  #drop .big{font-size:19px;font-weight:600;margin:10px 0 4px}
  #drop .small{color:var(--sub)}
  .icon{font-size:40px}
  button{font:inherit;border:0;border-radius:10px;padding:10px 16px;cursor:pointer}
  .primary{background:var(--accent);color:#fff;font-weight:600}
  .ghost{background:transparent;color:var(--accent)}
  .bar{height:8px;background:var(--line);border-radius:8px;overflow:hidden;margin:18px 0 8px}
  .bar i{display:block;height:100%;width:0;background:var(--accent);transition:width .3s}
  .muted{color:var(--sub)}
  .hidden{display:none}
  .result h2{margin:0 0 4px;font-size:20px}
  .file{display:flex;align-items:center;gap:14px;border:1px solid var(--line);border-radius:12px;padding:14px;margin:18px 0}
  .file .pdf{width:44px;height:54px;border-radius:6px;background:#e5484d;color:#fff;font-weight:700;font-size:12px;display:flex;align-items:flex-end;justify-content:center;padding-bottom:6px;flex:none}
  .file .name{font-weight:600;word-break:break-all}
  .row{display:flex;gap:10px;flex-wrap:wrap}
  .tip{background:var(--bg);border-radius:10px;padding:12px 14px;margin-top:16px}
  img.sheet{width:100%;border-radius:10px;border:1px solid var(--line);margin-top:16px}
  .warn{color:var(--warn)} .good{color:var(--good)}
  ul{padding-left:18px;margin:8px 0}
  footer{color:var(--sub);font-size:13px;margin-top:18px;max-width:620px;text-align:center}
</style></head>
<body>
<header><h1>FitPack</h1><span>Make any pile of files readable by AI</span></header>

<div class="card">
  <section id="start">
    <div id="drop" tabindex="0">
      <div class="icon">📦</div>
      <div class="big">Drop a zip, a folder, or files here</div>
      <div class="small">or click to choose files</div>
    </div>
    <input id="pick" type="file" multiple class="hidden">
    <details id="secBox" style="margin-top:16px">
      <summary style="cursor:pointer;color:var(--sub)">Research papers: keep only some sections</summary>
      <div class="muted" style="margin:10px 0 8px;font-size:13px">Leave this off for normal files. When on, each paper keeps its title and the sections you tick; a paper whose headings can't be found is kept whole, and the list says so.</div>
      <label style="display:block;margin:6px 0"><input type="checkbox" id="secOn"> <b>Only keep these sections</b></label>
      <div id="secList" style="display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:6px"></div>
    </details>
  </section>

  <section id="work" class="hidden">
    <div class="big" id="workTitle" style="font-weight:600;font-size:18px">Working…</div>
    <div class="bar"><i id="barFill"></i></div>
    <div class="muted" id="workDetail">&nbsp;</div>
  </section>

  <section id="done" class="hidden result">
    <h2 id="doneTitle">Ready</h2>
    <div class="muted" id="doneSummary"></div>
    <div id="files"></div>
    <div class="tip">👉 <b id="tipWhat">Drag this file into ChatGPT, Claude or Gemini.</b> Everything inside is numbered, so you can ask things like “which drawing shows the pipe supports?”</div>
    <div id="paperBox" class="tip hidden" style="background:color-mix(in srgb,var(--accent) 8%,transparent)">
      <b id="paperTitle"></b> Keep only some sections to make the file shorter, so the AI can read more papers at once:
      <div id="paperList" style="display:flex;flex-wrap:wrap;gap:6px 16px;margin:10px 0"></div>
      <button class="primary" id="paperGo">Make a shorter version</button>
    </div>
    <div id="bad"></div>
    <div class="muted" style="margin-top:14px;font-size:13px">Did the AI understand it? Anything confusing? <a href="#" class="fb">Tell me in 2 minutes</a> (no sign-in) — your files are never sent.</div>
    <img id="sheet" class="sheet hidden" alt="Overview of the images">
    <div class="muted" style="margin-top:16px;font-size:13px">Everything FitPack makes is kept in <b id="outRoot"></b> · <a href="#" id="openAll">open that folder</a></div>
    <div class="row" style="margin-top:12px"><button class="ghost" id="again">Pack something else</button></div>
  </section>

  <section id="fail" class="hidden">
    <h2 class="warn" style="margin-top:0">Something went wrong</h2>
    <div class="muted" id="failMsg"></div>
    <div class="row" style="margin-top:16px"><button class="primary" id="retry">Try again</button><button class="ghost fb">Report this problem</button></div>
  </section>
</div>
<footer>Runs only on this computer. Nothing is uploaded anywhere. · <a href="https://github.com/saltysalt0120/fitpack/releases/latest" target="_blank" rel="noopener" style="color:inherit" title="Opens the download page in your browser; FitPack itself never goes online">Check for updates (you have v__VERSION__)</a> · <a href="#" class="fb" style="color:inherit">Send feedback</a> · <a href="#" id="quit" style="color:inherit">Quit FitPack</a></footer>

<script>
const T = "__TOKEN__";
const SECS = [["abstract","Abstract",1],["intro","Introduction",0],["litreview","Literature review",1],["hypotheses","Hypotheses",1],
              ["method","Method",0],["results","Results",0],["discussion","Discussion",1],["conclusion","Conclusion",1],["references","References",0]];
const VERSION = "__VERSION__";
let lastJob = null;
function feedback(){
  window.open("https://docs.google.com/forms/d/e/1FAIpQLSfvrWlAzNFaWmaAqGV16Qg2ryDbBwifHG-ImLLgQd0kGqLSVg/viewform");
}
const $ = id => document.getElementById(id);
const show = id => ["start","work","done","fail"].forEach(s => $(s).classList.toggle("hidden", s !== id));
const api = (method, path, body, headers={}) =>
  fetch(path, {method, body, headers: {"X-FitPack-Token": T, ...headers}});

function mb(n){ return n > 1e6 ? (n/1e6).toFixed(1)+" MB" : Math.max(1,Math.round(n/1e3))+" KB"; }

async function readEntry(entry, prefix, out){
  if (entry.isFile){
    const f = await new Promise((res, rej) => entry.file(res, rej));
    out.push({file:f, path: prefix + f.name});
  } else if (entry.isDirectory){
    const reader = entry.createReader();
    let batch;
    do {
      batch = await new Promise((res, rej) => reader.readEntries(res, rej));
      for (const e of batch) await readEntry(e, prefix + entry.name + "/", out);
    } while (batch.length);
  }
}

async function collect(dt){
  const out = [];
  const entries = [...dt.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (entries.length){ for (const e of entries) await readEntry(e, "", out); }
  else { for (const f of dt.files) out.push({file:f, path:f.name}); }
  return out.filter(x => !x.path.split("/").some(p => p === ".DS_Store" || p === "__MACOSX"));
}

async function pack(items){
  if (!items.length) return;
  const tops = new Set(items.map(x => x.path.split("/")[0]));
  const label = items.length === 1 ? items[0].path
              : tops.size === 1 && items[0].path.includes("/") ? [...tops][0]
              : `${items.length} files`;
  show("work");
  $("workTitle").textContent = "Copying files…";
  const total = items.reduce((a, x) => a + x.file.size, 0);
  let sent = 0;
  try{
    const sections = $("secOn").checked ? [...document.querySelectorAll(".sec:checked")].map(c => c.value) : [];
    const {id} = await (await api("POST","/api/new", JSON.stringify({label, sections}), {"Content-Type":"application/json"})).json();
    for (const x of items){
      $("workDetail").textContent = x.path;
      const r = await api("PUT", "/api/upload/"+id+"/"+x.path.split("/").map(encodeURIComponent).join("/"), x.file);
      if (!r.ok) throw new Error("Could not copy " + x.path);
      sent += x.file.size;
      $("barFill").style.width = (total ? 40*sent/total : 40) + "%";
    }
    await api("POST","/api/start/"+id);
    lastId = id;
    poll(id);
  }catch(e){ fail(e.message); }
}

async function poll(id){
  const j = await (await fetch("/api/job/"+id+"?t="+T)).json();
  if (j.state === "working"){
    $("workTitle").textContent = j.stage === "packing" ? "Building one file for your AI…" : "Making each file readable…";
    $("workDetail").textContent = j.stage === "packing" ? (j.current ? `Adding images and scans · ${j.current}` : "")
                                : j.current ? `${j.done} done · ${j.current}` : "";
    const w = j.stage === "packing" ? 90 : Math.min(85, 40 + j.done * 1.5);
    $("barFill").style.width = w + "%";
    return setTimeout(() => poll(id), 500);
  }
  if (j.state === "error") return fail(j.error);
  $("barFill").style.width = "100%";
  done(j);
}

let lastId = null;
function done(j){
  lastJob = j;
  $("outRoot").textContent = (j.out_root || "").replace(/^.*[\\/](Users|home)[\\/][^\\/]+/, "~");
  $("openAll").onclick = e => { e.preventDefault(); api("POST","/api/reveal", JSON.stringify({path: j.folder}), {"Content-Type":"application/json"}); };
  const pb = $("paperBox");
  if (j.papers > 0 && !(j.used_sections || []).length){
    $("paperTitle").textContent = j.papers === 1 ? "This looks like a research paper." : `${j.papers} files look like research papers.`;
    $("paperList").innerHTML = "";
    for (const c of document.querySelectorAll(".sec")){
      const l = document.createElement("label");
      l.innerHTML = `<input type="checkbox" class="sec2" value="${c.value}"> ${c.parentElement.textContent.trim()}`;
      l.querySelector("input").checked = c.checked;
      $("paperList").append(l);
    }
    pb.classList.remove("hidden");
  } else pb.classList.add("hidden");
  show("done");
  const bad = j.unreadable.length;
  $("doneTitle").textContent = bad ? "Ready, with a few gaps" : "Ready";
  $("doneTitle").className = bad ? "warn" : "good";
  $("doneSummary").textContent = `${j.readable} of ${j.total} files can be read by AI` + (j.bundles.some(b => /_part\d+of\d+\./.test(b)) ? " · large, so split into parts to stay under upload limits" : "");
  $("files").innerHTML = "";
  j.bundles.forEach((p, i) => {
    const name = p.split(/[\\/]/).pop();
    const ext = name.split(".").pop().toUpperCase();
    const div = document.createElement("div");
    div.className = "file";
    div.innerHTML = `<div class="pdf" style="background:${ext === "MD" ? "#2b6cb0" : "#e5484d"}">${ext}</div><div style="flex:1;min-width:0"><div class="name"></div><div class="muted">${mb((j.sizes || [])[i] || 0)} · ${ext === "MD" ? "all the text" : "images and scans"}</div></div>`;
    div.querySelector(".name").textContent = name;
    const reveal = document.createElement("button");
    reveal.className = "primary"; reveal.textContent = navigator.platform.startsWith("Win") ? "Show in folder" : "Show in Finder";
    reveal.onclick = () => api("POST","/api/reveal", JSON.stringify({path:p}), {"Content-Type":"application/json"});
    const dl = document.createElement("a");
    dl.className = "ghost"; dl.textContent = "Download"; dl.style.cssText = "padding:10px 12px;text-decoration:none;color:var(--accent)";
    dl.href = "/file/x?dl=1&t="+T+"&p="+encodeURIComponent(p);
    div.append(reveal, dl);
    $("files").append(div);
  });
  $("tipWhat").textContent = j.bundles.length > 1 ? `Drag these ${j.bundles.length} files into ChatGPT, Claude or Gemini.` : "Drag this file into ChatGPT, Claude or Gemini.";
  $("bad").innerHTML = "";
  if (bad){
    const box = document.createElement("div");
    box.style.marginTop = "16px";
    box.innerHTML = `<b class="warn">Could not read ${bad} file${bad>1?"s":""}</b> — the AI will be told these are missing, so it won't guess:<ul></ul>`;
    for (const u of j.unreadable.slice(0, 8)){
      const li = document.createElement("li"); li.textContent = `${u.name.split("/").pop()} — ${u.why}`; box.querySelector("ul").append(li);
    }
    if (bad > 8){ const li = document.createElement("li"); li.textContent = `…and ${bad-8} more`; box.querySelector("ul").append(li); }
    $("bad").append(box);
  }
  if (j.sheet){ $("sheet").src = "/file/x?t="+T+"&p="+encodeURIComponent(j.sheet); $("sheet").classList.remove("hidden"); }
  else $("sheet").classList.add("hidden");
}

function fail(msg){ lastJob = {error: msg}; show("fail"); $("failMsg").textContent = msg; }

const drop = $("drop");
["dragenter","dragover"].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave","drop"].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); if (ev === "drop" || e.target === document.documentElement) drop.classList.remove("over"); }));
document.addEventListener("drop", async e => { if (!$("start").classList.contains("hidden")) pack(await collect(e.dataTransfer)); });
drop.onclick = () => $("pick").click();
drop.onkeydown = e => { if (e.key === "Enter" || e.key === " ") $("pick").click(); };
$("pick").onchange = () => pack([...$("pick").files].map(f => ({file:f, path:f.name})));
(function(){
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem("fitpack-sections") || "null"); } catch (e) {}
  for (const [k, name, def] of SECS){
    const l = document.createElement("label");
    l.innerHTML = `<input type="checkbox" class="sec" value="${k}"> ${name}`;
    l.querySelector("input").checked = saved ? saved.keep.includes(k) : !!def;
    $("secList").append(l);
  }
  if (saved && saved.on){ $("secOn").checked = true; $("secBox").open = true; }
  const store = () => { try { localStorage.setItem("fitpack-sections", JSON.stringify({on: $("secOn").checked,
      keep: [...document.querySelectorAll(".sec:checked")].map(c => c.value)})); } catch (e) {} };
  $("secBox").addEventListener("change", store);
})();
document.querySelectorAll(".fb").forEach(a => a.onclick = e => { e.preventDefault(); feedback(); });
$("paperGo").onclick = async () => {
  const sections = [...document.querySelectorAll(".sec2:checked")].map(c => c.value);
  if (!sections.length) return;
  show("work"); $("workTitle").textContent = "Keeping only the chosen sections…"; $("barFill").style.width = "50%";
  const r = await api("POST","/api/refilter/"+lastId, JSON.stringify({sections}), {"Content-Type":"application/json"});
  if (!r.ok) return fail("The original files are no longer available. Drop them in again with the sections option turned on.");
  const {id} = await r.json(); lastId = id; poll(id);
};
$("quit").onclick = async e => { e.preventDefault(); await api("POST","/api/quit"); document.body.innerHTML = "<p style='margin:80px auto;color:gray'>FitPack has stopped. You can close this tab.</p>"; };
$("again").onclick = $("retry").onclick = () => { $("pick").value = ""; $("barFill").style.width = "0"; show("start"); };
</script>
</body></html>
"""

if __name__ == "__main__":
    sys.exit(main())
