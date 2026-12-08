"""Fetch the model files from Hugging Face (or a mirror) into a local directory, or check a local copy.

Used by ``humantalk install`` so the download happens during setup, not on the first polish. Standard library
only. Downloads are resumable: an interrupted file is kept as ``<name>.part`` and continued next time.

Two kinds of model files:

- ``bf16``: the merged safetensors weights plus config and tokenizer (transformers, vLLM), about 23.4 GB
- ``gguf``: one ``humantalk-12b-<quant>.gguf`` (llama.cpp, Ollama), 7.4-23.8 GB
"""
from __future__ import annotations

import errno
import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config
from .backends import REPO
from .tui import t

ENDPOINTS = {"hf": "https://huggingface.co", "mirror": "https://hf-mirror.com"}
UA = {"User-Agent": "humantalk-installer"}
BF16_SUFFIXES = (".json", ".jinja", ".safetensors")  # root files the bf16 weights need (not README, LICENSE, GGUF)


def default_dir() -> Path:
    return config.cache_dir() / "models" / "HumanTalk"


def gguf_name(quant: str) -> str:
    return f"humantalk-12b-{quant}.gguf"


def free_gb(path: Path) -> float:
    import shutil
    p = Path(path).expanduser()
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1e9


# ───────────────────────────────────────────────────────────── network

def _get(url: str, timeout: float = 30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)


def probe(endpoints: dict[str, str], repo: str = REPO, timeout: float = 6) -> dict[str, float | None]:
    """Response time in seconds of each endpoint's model API (None when unreachable), probed in parallel."""
    return probe_urls({k: f"{base}/api/models/{repo}" for k, base in endpoints.items()}, timeout)


def probe_urls(urls: dict[str, str], timeout: float = 6) -> dict[str, float | None]:
    """Seconds until each URL starts answering (None when unreachable), all probed at once."""
    out: dict[str, float | None] = {}

    def one(key, url):
        t0 = time.time()
        try:
            with _get(url, timeout) as r:
                r.read(1)
            out[key] = time.time() - t0
        except Exception:
            out[key] = None

    threads = [threading.Thread(target=one, args=kv, daemon=True) for kv in urls.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 1)
    return {k: out.get(k) for k in urls}


def list_files(endpoint: str, repo: str = REPO) -> dict[str, int]:
    """{path: size} of the files at the top of the repository."""
    with _get(f"{endpoint}/api/models/{repo}/tree/main") as r:
        items = json.load(r)
    return {x["path"]: int(x.get("size") or 0) for x in items if x.get("type") == "file"}


def wanted(files: dict[str, int], kind: str, quant: str | None) -> dict[str, int]:
    if kind == "gguf":
        name = gguf_name(quant)
        if name not in files:
            raise RuntimeError(t(f"{name} 不在模型仓库中", f"{name} is not in the model repository"))
        return {name: files[name]}
    return {p: s for p, s in files.items() if "/" not in p and p.endswith(BF16_SUFFIXES)}


RETRIES = 5
_FATAL_ERRNOS = {errno.ENOSPC, errno.EACCES, errno.EROFS, errno.EDQUOT if hasattr(errno, "EDQUOT") else errno.ENOSPC}


def download_file(url: str, dest: Path, on_progress=None, on_retry=None, retries: int = RETRIES):
    """Download ``url`` to ``dest``, resuming ``dest.part`` if present. ``on_progress(done, total)``.

    A stalled or dropped connection (common on long downloads) is retried up to ``retries`` times, each time
    continuing where it stopped; ``on_retry(attempt, retries, error)`` is told. Disk errors are not retried.
    """
    tmp = dest.with_name(dest.name + ".part")
    for attempt in range(retries + 1):
        try:
            return _download_once(url, dest, tmp, on_progress)
        except urllib.error.HTTPError as e:
            if e.code == 416 and tmp.exists():  # the partial file does not fit the remote one: start over
                tmp.unlink()
                continue
            if e.code < 500 and e.code != 429 or attempt == retries:
                raise
            err = e
        except (http.client.HTTPException, OSError) as e:
            if getattr(e, "errno", None) in _FATAL_ERRNOS or attempt == retries:
                raise
            err = e
        if on_retry:
            on_retry(attempt + 1, retries, err)
        time.sleep(min(2 ** attempt, 20))


def _download_once(url: str, dest: Path, tmp: Path, on_progress):
    have = tmp.stat().st_size if tmp.exists() else 0
    req = urllib.request.Request(url, headers={**UA, **({"Range": f"bytes={have}-"} if have else {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        length = int(r.headers.get("Content-Length") or 0)
        if have and r.status == 206:
            mode, done, total = "ab", have, have + length
        else:
            mode, done, total = "wb", 0, length
        with open(tmp, mode) as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    if total and done < total:
        raise http.client.IncompleteRead(b"", total - done)
    tmp.replace(dest)


def fetch(endpoint: str, files: dict[str, int], dest: Path, repo: str = REPO, on_progress=None, on_retry=None):
    """Download ``files`` ({name: size}) into ``dest``, skipping complete ones.
    ``on_progress(done_bytes, total_bytes, name, index, count)`` reports the whole batch."""
    dest.mkdir(parents=True, exist_ok=True)
    total = sum(files.values())
    base = 0
    todo = list(files.items())
    for i, (name, size) in enumerate(todo, 1):
        target = dest / name
        if target.is_file() and target.stat().st_size == size:
            base += size
            continue
        cb = (lambda d, _t, n=name, i=i: on_progress(base + d, total, n, i, len(todo))) if on_progress else None
        download_file(f"{endpoint}/{repo}/resolve/main/{name}", target, cb, on_retry)
        got = target.stat().st_size
        if size and got != size:
            target.unlink()
            raise RuntimeError(t(f"{name} 下载不完整（{got} / {size} 字节），请重试", f"{name} is incomplete ({got} / {size} bytes); retry"))
        base += size


def missing_bytes(files: dict[str, int], dest: Path) -> int:
    """Bytes still to download (complete files and partial .part files count as present)."""
    left = 0
    for name, size in files.items():
        f, part = dest / name, dest / (name + ".part")
        if f.is_file() and f.stat().st_size == size:
            continue
        left += size - (part.stat().st_size if part.is_file() else 0)
    return max(left, 0)


# ───────────────────────────────────────────────────────────── local copies

def check_local(path: str | Path, kind: str, quant: str | None) -> tuple[dict | None, str]:
    """Is ``path`` a usable local copy? Returns ({"repo": dir[, "gguf": file]}, "") or (None, what is wrong).

    ``kind`` bf16: a directory with config.json, the tokenizer and every shard named in the index.
    ``kind`` gguf: a .gguf file, or a directory holding humantalk-12b-<quant>.gguf.
    """
    p = Path(str(path).strip().strip('"').strip("'")).expanduser()
    if not p.exists():
        return None, t(f"{p} 不存在", f"{p} does not exist")
    p = p.resolve()
    if kind == "gguf":
        if p.is_file():
            if p.suffix.lower() != ".gguf":
                return None, t(f"{p.name} 不是 .gguf 文件", f"{p.name} is not a .gguf file")
            m = re.fullmatch(r"humantalk-12b-(.+)\.gguf", p.name, flags=re.I)
            return {"repo": str(p.parent), "gguf": str(p), **({"quant": m.group(1)} if m else {})}, ""
        f = p / gguf_name(quant)
        if f.is_file():
            return {"repo": str(p)}, ""
        others = sorted(x.name for x in p.glob("*.gguf"))
        if others:
            return None, t(f"{p} 中没有 {gguf_name(quant)}（现有：{', '.join(others)}）；请选择其他模型文件，或直接指定 .gguf 文件路径",
                            f"{p} has no {gguf_name(quant)} (it has {', '.join(others)}); choose another model file or give the .gguf file itself")
        return None, t(f"{p} 中没有 .gguf 文件", f"{p} holds no .gguf file")
    if not p.is_dir():
        return None, t(f"{p} 不是目录（transformers / vLLM 需要包含 safetensors 权重的目录）",
                        f"{p} is not a directory (transformers / vLLM need the directory with the safetensors weights)")
    need = ["config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors.index.json"]
    lacking = [n for n in need if not (p / n).is_file()]
    if not lacking:
        try:
            shards = set(json.loads((p / "model.safetensors.index.json").read_text(encoding="utf-8"))["weight_map"].values())
        except (ValueError, KeyError) as e:
            return None, t(f"model.safetensors.index.json 无法读取：{e}", f"cannot read model.safetensors.index.json: {e}")
        lacking = sorted(s for s in shards if not (p / s).is_file())
    if lacking:
        return None, t(f"{p} 缺少 {', '.join(lacking[:4])}{' 等' if len(lacking) > 4 else ''}",
                        f"{p} lacks {', '.join(lacking[:4])}{' and more' if len(lacking) > 4 else ''}")
    return {"repo": str(p)}, ""


def is_complete(path: str | Path, kind: str, quant: str | None) -> bool:
    return check_local(path, kind, quant)[0] is not None
