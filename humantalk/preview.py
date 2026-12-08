"""``humantalk polish`` typed alone in a terminal (formerly ``humantalk preview``): a polishing page served from this computer and opened in the browser.

The model is loaded once, in the background, while the page is already up. Drafts are polished by the same
code as ``humantalk polish`` (same chunking, retry and checks), with the output streamed to the page. Runs are
kept in a local history file. Only the standard library is used; the server listens on 127.0.0.1 unless told
otherwise, and nothing is sent anywhere else.
"""
from __future__ import annotations

import difflib
import html
import json
import os
import re
import signal
import sys
import threading
import time
import uuid
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from . import __version__, config
from .core import Polisher
from .textfix import fix_lookalikes

WEB = files("humantalk") / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/examples.json": ("examples.json", "application/json; charset=utf-8"),
}
MAX_BODY = 20 * 1024 * 1024          # request bodies (drafts, imported files)
HISTORY_LIMIT = 200                  # older runs are dropped from the history file
TEXT_EVERY = 0.08                    # seconds between streamed text updates sent to the page
CJK = re.compile("[\u4e00-\u9fff]")  # as in chunking: drafts without Chinese are refused


def msg(zh: str, en: str) -> dict:
    return {"zh": zh, "en": en}


class Cancelled(Exception):
    """The page went away (stop button, closed tab) while a draft was being polished."""


# ───────────────────────────────────────────────────────────── diff marks

PUNCT = set("，。；：、！？“”‘’（）《》—…·,.;:!?()[] 　\n")


def _esc(s: str) -> str:
    return html.escape(s).replace("\n", "<br>")


def _mark(s: str, tag: str) -> str:
    if all(c in PUNCT for c in s):  # a lone comma or space reads as noise, not an edit
        return _esc(s)
    return "<br>".join(f"<{tag}>{html.escape(line)}</{tag}>" if line else "" for line in s.split("\n"))


def diff_runs(a: str, b: str, min_equal: int = 4):
    """Character diff as (kind, text) runs; equal islands shorter than min_equal between edits are folded in."""
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    merged = []
    for k, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal" and 0 < k < len(ops) - 1 and (i2 - i1) < min_equal and a[i1:i2].strip("，。；：、") != "":
            tag = "replace"
        if merged and tag != "equal" and merged[-1][0] != "equal":
            p = merged[-1]
            merged[-1] = ("replace", p[1], i2, p[3], j2)
        else:
            merged.append((tag, i1, i2, j1, j2))
    runs = []
    for tag, i1, i2, j1, j2 in merged:
        if tag == "equal":
            runs.append(("eq", a[i1:i2]))
        else:
            if i2 > i1:
                runs.append(("del", a[i1:i2]))
            if j2 > j1:
                runs.append(("ins", b[j1:j2]))
    return runs


def marks(pairs) -> dict:
    """HTML for the draft with deletions marked and the output with insertions marked.

    ``pairs`` is a list of (leading text, draft chunk, output chunk, following text); the leading and following
    text (blank lines between chunks) is copied as is. Chunks diffed one by one keep long documents fast.
    A chunk rewritten almost entirely is shown unmarked, since marks would cover all of it.
    """
    left, right, n_del, n_ins, whole = [], [], 0, 0, False
    for before, a, b, after in pairs:
        left.append(_esc(before))
        right.append(_esc(before))
        if a == b:
            left.append(_esc(a))
            right.append(_esc(b))
        else:
            runs = diff_runs(a, b)
            d = sum(len(t) for k, t in runs if k == "del")
            i = sum(len(t) for k, t in runs if k == "ins")
            n_del, n_ins = n_del + d, n_ins + i
            if i > 0.72 * max(len(b), 1):
                whole = True
                left.append(_esc(a))
                right.append(_esc(b))
            else:
                left.append("".join(_esc(t) if k == "eq" else _mark(t, "del") for k, t in runs if k != "ins"))
                right.append("".join(_esc(t) if k == "eq" else _mark(t, "ins") for k, t in runs if k != "del"))
        left.append(_esc(after))
        right.append(_esc(after))
    return {"left": "".join(left), "right": "".join(right), "n_del": n_del, "n_ins": n_ins, "rewritten": whole}


# ───────────────────────────────────────────────────────────── importing .docx / PDF / text

CJK_CH = r"\u2e80-\u2fff\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef“”‘’…—"
SENT_END = "。！？；：…”’）】」』!?"


def clean_text(text: str) -> str:
    """Undo the layout noise that PDF / Word extraction leaves in Chinese text: spaces between Chinese characters,
    lines broken mid-sentence, hyphenated English words split across lines, stray invisible characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    text = re.sub(r"[\u200b-\u200d\u2060\ufeff\u00ad]", "", text)            # zero-width, BOM, soft hyphen
    text = re.sub(r"[\u00a0\u3000\t]", " ", text)                                 # odd spaces -> plain space
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    # a single line break inside a paragraph: a PDF line wrap. Keep it as a paragraph break only after a
    # sentence end; otherwise join the lines (with a space only between two Latin words).
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)

    def join(m):
        a, b = m.group(1), m.group(2)
        if a in SENT_END:
            return a + "\n\n" + b
        if re.match(rf"[{CJK_CH}]", a) or re.match(rf"[{CJK_CH}]", b):
            return a + b
        return a + " " + b
    text = re.sub(r"([^\n])\n(?!\n)([^\n])", join, text)
    text = re.sub(rf"(?<=[{CJK_CH}]) +(?=[{CJK_CH}])", "", text)                    # spaces between Chinese characters
    text = re.sub(rf"(?<=[{CJK_CH}]) +(?=[，。；：、！？）】」』”’])", "", text)
    text = re.sub(r" {2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_text(path) -> str:
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.iter(W + "p"):
        bits = []
        for node in p.iter():
            if node.tag == W + "t" and node.text:
                bits.append(node.text)
            elif node.tag == W + "tab":
                bits.append("\t")
            elif node.tag in (W + "br", W + "cr"):
                bits.append("\n")
        line = "".join(bits).strip()
        if line:
            paras.append(line)
    return "\n\n".join(paras)


def pdf_text(path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError(msg("导入 PDF 需要 pypdf：pip install pypdf", "Importing PDF needs pypdf: pip install pypdf"))
    pages = [(pg.extract_text() or "").strip() for pg in PdfReader(path).pages]
    return "\n\n".join(p for p in pages if p)


def import_file(name: str, data: bytes) -> str:
    """Text of an uploaded file. .docx and PDF are cleaned of layout noise; .txt and .md are taken as they are."""
    import io
    ext = Path(name).suffix.lower()
    if ext in (".txt", ".md", ".markdown"):
        for enc in ("utf-8-sig", "gb18030"):
            try:
                return data.decode(enc).replace("\r\n", "\n").strip()
            except UnicodeDecodeError:
                pass
        raise ValueError(msg("无法识别文件编码，请另存为 UTF-8。", "Unknown text encoding; save the file as UTF-8."))
    if ext == ".docx":
        return clean_text(docx_text(io.BytesIO(data)))
    if ext == ".pdf":
        return clean_text(pdf_text(io.BytesIO(data)))
    raise ValueError(msg("只支持 .docx、PDF、.txt 和 .md。", "Only .docx, PDF, .txt and .md are supported."))


# ───────────────────────────────────────────────────────────── history

class History:
    """Past runs, newest first. Kept in a JSON file, or only in memory when ``path`` is None."""

    def __init__(self, path: Path | None, limit: int = HISTORY_LIMIT):
        self.path, self.limit, self.lock = path, limit, threading.Lock()
        self.items: list[dict] = []
        if path and path.exists():
            try:
                self.items = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                path.replace(path.with_suffix(".broken.json"))  # keep it for the user, start a fresh one

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def brief(item: dict) -> dict:
        """What the list shows: everything but the full texts and marks."""
        out = {k: v for k, v in item.items() if k not in ("draft", "text", "marks")}
        out["draft_head"] = item["draft"][:120]
        out["text_head"] = item["text"][:120]
        return out

    def add(self, item: dict):
        with self.lock:
            self.items.insert(0, item)
            del self.items[self.limit:]
            self._save()

    def list(self) -> list[dict]:
        with self.lock:
            return [self.brief(i) for i in self.items]

    def get(self, item_id: str) -> dict | None:
        with self.lock:
            return next((i for i in self.items if i["id"] == item_id), None)

    def delete(self, item_id: str | None = None):
        """Delete one run, or all of them when ``item_id`` is None."""
        with self.lock:
            self.items = [i for i in self.items if i["id"] != item_id] if item_id else []
            self._save()


# ───────────────────────────────────────────────────────────── model

class Engine:
    """Holds the model, loaded before the page is served, and runs one draft at a time."""

    def __init__(self, backend, max_chars: int, retry: bool):
        self.backend, self.max_chars, self.retry = backend, max_chars, retry
        self.state, self.error = "ready", None  # the page also knows "loading" / "error" from older versions
        self.busy = threading.Lock()

    def backend_name(self) -> str | None:
        return getattr(self.backend, "name", type(self.backend).__name__) if self.backend else None

    def close(self):
        if self.backend:
            self.backend.close()


def load_backend(make_backend, show_progress: bool = True):
    """Load the model in the foreground, before any port is opened. Raises if it cannot be loaded.

    ``show_progress``: let the model's own output (e.g. transformers downloading the weights on a first run
    without `humantalk install`) through; otherwise show a spinner and keep the terminal tidy.
    """
    import contextlib
    import io
    from . import serve, tui
    from .tui import t
    log = config.cache_dir() / "llama-server.log"
    t0 = time.time()
    if show_progress:
        tui.say("info", t("正在加载模型（首次运行需先下载模型）……", "Loading the model (the first run downloads it first)…"))
        backend = make_backend()
    else:
        with tui.Spinner(t("正在加载模型", "Loading the model"), detail=lambda: serve.log_tail(log) if log.exists() else ""), \
                contextlib.redirect_stderr(io.StringIO()):
            backend = make_backend()
    url = getattr(backend, "base_url", None)
    if getattr(backend, "name", "") == "server":  # nothing is loaded here: make sure the service answers
        if not serve.healthy(url + "/v1"):
            backend.close()
            raise RuntimeError(t(f"无法连接模型服务 {url}/v1；请确认服务已启动（本地服务可通过 humantalk serve 启动）",
                                 f"cannot reach the model server {url}/v1; make sure it runs (a local one: humantalk serve)"))
        tui.say("ok", t(f"已连接模型服务：{url}/v1", f"connected to the model server: {url}/v1"))
    else:
        took = tui.duration(time.time() - t0)
        tui.say("ok", t(f"模型已就绪（{getattr(backend, 'name', '')}，用时 {took}）", f"model ready ({getattr(backend, 'name', '')}, {took})"))
    return backend


# ───────────────────────────────────────────────────────────── HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = f"HumanTalk/{__version__}"
    app: "Preview"  # set on the subclass made by Preview

    def log_message(self, fmt, *args):  # keep the terminal for progress and errors
        pass

    # ── guards: only this page may talk to the API (no DNS rebinding, no requests from other sites)

    def _allowed(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        if self.app.check_host and urlsplit("//" + host).hostname not in ("127.0.0.1", "localhost", "::1"):
            return False
        origin = self.headers.get("Origin")
        return not origin or urlsplit(origin).netloc.lower() == host

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _fail(self, code: int, zh: str, en: str):
        self._json({"error": msg(zh, en)}, code)

    def _body(self) -> bytes | None:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            self._fail(413, "内容超过 20 MB。", "The request is larger than 20 MB.")
            return None
        return self.rfile.read(n)

    # ── routes

    def do_GET(self):
        if not self._allowed():
            return self._send(403, b"forbidden", "text/plain")
        path = urlsplit(self.path).path
        if path in STATIC:
            name, ctype = STATIC[path]
            extra = {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"}
            return self._send(200, (WEB / name).read_bytes(), ctype, extra)
        if path == "/api/status":
            e = self.app.engine
            return self._json({"state": e.state, "error": e.error, "backend": e.backend_name(), "busy": e.busy.locked(),
                               "max_chars": e.max_chars, "history_file": str(self.app.history.path or ""),
                               "version": __version__})
        if path == "/api/history":
            return self._json(self.app.history.list())
        if path.startswith("/api/history/"):
            item = self.app.history.get(path.rsplit("/", 1)[1])
            return self._json(item) if item else self._fail(404, "记录不存在。", "No such record.")
        self._send(404, b"not found", "text/plain")

    def do_DELETE(self):
        if not self._allowed():
            return self._send(403, b"forbidden", "text/plain")
        path = urlsplit(self.path).path
        if path == "/api/history":
            self.app.history.delete(None)
            return self._json({"ok": True})
        if path.startswith("/api/history/"):
            self.app.history.delete(path.rsplit("/", 1)[1])
            return self._json({"ok": True})
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._allowed():
            return self._send(403, b"forbidden", "text/plain")
        path = urlsplit(self.path).path
        if path == "/api/polish":
            return self._polish()
        if path == "/api/import":
            return self._import()
        self._send(404, b"not found", "text/plain")

    def _import(self):
        data = self._body()
        if data is None:
            return
        name = unquote(self.headers.get("X-Filename") or "")
        try:
            text, fixed = fix_lookalikes(import_file(name, data))  # PDF fonts often map 文 to ⽂ (U+2F42) and the like
        except ValueError as e:
            err = e.args[0] if e.args and isinstance(e.args[0], dict) else msg(f"读取失败：{e}", f"Could not read the file: {e}")
            return self._json({"error": err}, 400)
        except Exception as e:
            return self._fail(400, f"读取失败：{e}", f"Could not read the file: {e}")
        if not text:
            return self._fail(400, "没有读到文字（扫描版 PDF 不支持）。", "No text found (scanned PDFs are not supported).")
        self._json({"text": text, "fixed": fixed})

    def _polish(self):
        if "json" not in (self.headers.get("Content-Type") or ""):
            return self._fail(415, "请求格式不对。", "Expected JSON.")
        raw = self._body()
        if raw is None:
            return
        try:
            req = json.loads(raw)
        except ValueError:
            return self._fail(400, "请求格式不对。", "Malformed JSON.")
        engine = self.app.engine
        text = fix_lookalikes(str(req.get("text") or ""))[0].strip()  # pasted from a PDF, too
        split = bool(req.get("split", True))
        if not text:
            return self._fail(400, "请先输入要润色的中文。", "Please enter some Chinese text first.")
        if not CJK.search(text):
            return self._fail(400, "HumanTalk 只润色中文。", "HumanTalk only polishes Chinese.")
        if not split and len(text) > engine.max_chars:
            return self._fail(400, f"不分片时一次最多 {engine.max_chars:,} 字，请打开分片或删减。",
                              f"Without splitting the limit is {engine.max_chars:,} characters; turn splitting on or shorten the text.")
        if engine.state != "ready":
            return self._fail(503, "模型还没有加载好。", "The model is not ready yet.") if engine.state == "loading" else \
                self._fail(503, f"模型加载失败：{engine.error}", f"The model failed to load: {engine.error}")
        if not engine.busy.acquire(blocking=False):
            return self._fail(409, "正在润色另一篇，请等它完成。", "Another draft is being polished; wait for it to finish.")
        try:
            self._run(engine, text, split)
        finally:
            engine.busy.release()

    def _run(self, engine: Engine, text: str, split: bool):
        """Stream the run to the page as newline-delimited JSON events."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.close_connection = True

        def send(obj):
            try:
                self.wfile.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as e:
                raise Cancelled() from e

        chunks, outs, last = [], {}, [0.0]

        def on_event(kind, **d):
            nonlocal chunks
            if kind == "plan":
                chunks = d["chunks"]
                send({"type": "plan", "chunks": [{"chars": len(c.text), "polish": c.needs_polish, "prefix": c.prefix,
                                                   "sep": c.separator} for c in chunks]})
            elif kind == "chunk_start":
                send({"type": "chunk_start", **d})
            elif kind == "text":
                now = time.monotonic()
                if now - last[0] >= TEXT_EVERY:
                    last[0] = now
                    send({"type": "text", "index": d["index"], "text": d["text"].lstrip()})
            elif kind == "retry":
                send({"type": "retry", **d})
            elif kind == "chunk_done":
                outs[d["index"]] = d["text"]
                send({"type": "chunk_done", "index": d["index"], "text": d["text"], "status": d["stat"]["status"]})

        polisher = Polisher(engine.backend, max_chars=engine.max_chars, split=split, retry=engine.retry,
                            progress=True, on_event=on_event)
        t0 = time.time()
        try:
            result = polisher.polish(text)
        except Cancelled:
            print("[humantalk] stopped from the page", file=sys.stderr)
            return
        except Exception as e:
            try:
                send({"type": "error", "error": msg(f"润色失败：{e}", f"Polishing failed: {e}")})
            except Cancelled:
                pass
            return
        summary = polisher.summary()
        summary["wall_seconds"] = round(time.time() - t0, 2)
        m = marks([(c.prefix, c.text, outs[k], c.separator) for k, c in enumerate(chunks)])
        item = {"id": uuid.uuid4().hex[:12], "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "draft": text, "text": result,
                "split": split, "backend": summary["backend"], "chars_in": len(text), "chars_out": len(result),
                "n_del": m["n_del"], "n_ins": m["n_ins"], "chunks": summary["polished"],
                "kept_original": summary["kept_original"], "retried": summary["retried"],
                "seconds": summary["wall_seconds"], "marks": m}
        self.app.history.add(item)
        try:
            send({"type": "done", "item": item, "summary": summary})
        except Cancelled:
            pass


class Preview:
    def __init__(self, backend, max_chars: int = 6000, retry: bool = True, history: bool = True,
                 host: str = "127.0.0.1", port: int = 7860):
        self.engine = Engine(backend, max_chars, retry)
        self.history = History(config.cache_dir() / "preview-history.json" if history else None)
        # Pages reached through another name (a LAN address with --host 0.0.0.0) are allowed only when the
        # user chose to listen beyond this machine.
        self.check_host = host in ("127.0.0.1", "localhost", "::1")
        handler = type("BoundHandler", (Handler,), {"app": self})
        self.server = self._bind(handler, host, port)
        self.requested_port = port

    @staticmethod
    def _bind(handler, host: str, port: int):
        """Use the requested port; if the default one is taken, try the next few."""
        last = None
        for p in range(port, port + 20):
            try:
                return ThreadingHTTPServer((host, p), handler)
            except OSError as e:
                last = e
        raise RuntimeError(f"could not listen on {host}:{port}-{port + 19}: {last}")

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        return f"http://{'[' + shown + ']' if ':' in shown else shown}:{port}/"

    def serve(self, open_browser: bool = True):
        from . import tui
        from .tui import t
        self.server.daemon_threads = True
        port = self.server.server_address[1]
        if port != self.requested_port:
            tui.say("info", t(f"端口 {self.requested_port} 已被占用（可能已有另一个浏览器界面在运行），改用 {port}",
                              f"port {self.requested_port} is taken (another browser page running?); using {port}"))
        tui.say("ok", t("浏览器界面：", "browser page: ") + tui.bold(self.url) + "  " + tui.dim(t("Ctrl+C 停止", "Ctrl+C stops it")))
        history = self.history.path or t("仅保存在内存中（--no-history）", "kept in memory only (--no-history)")
        print(tui.dim(t(f"  润色记录：{history}", f"  history: {history}")))
        if open_browser:
            if _can_open_browser():
                threading.Timer(0.3, lambda: webbrowser.open(self.url)).start()
            else:
                print(tui.dim(t(f"  未检测到图形界面，请在浏览器中打开上述地址（通过 SSH 访问时：ssh -L {port}:127.0.0.1:{port} <本机地址>）",
                                f"  No desktop here: open the address above in your browser "
                                f"(over SSH: ssh -L {port}:127.0.0.1:{port} <this host>)")))
        # `kill` or a closed terminal must also stop llama-server, which atexit alone would leave running.
        for name in ("SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), _interrupt)
        try:
            self.server.serve_forever()
        except KeyboardInterrupt:
            print()
            tui.say("info", t("已停止浏览器界面。", "Stopped the browser page."))
        finally:
            self.server.server_close()
            self.engine.close()


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def _can_open_browser() -> bool:
    """On Linux without a display, webbrowser would start a text browser inside this terminal; don't."""
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def run(make_backend, max_chars=6000, retry=True, history=True, host="127.0.0.1", port=7860, open_browser=True,
        show_progress=False):
    """Load the model first; only then open the port and the browser."""
    backend = load_backend(make_backend, show_progress)
    try:
        app = Preview(backend, max_chars=max_chars, retry=retry, history=history, host=host, port=port)
    except BaseException:
        backend.close()
        raise
    app.serve(open_browser)
