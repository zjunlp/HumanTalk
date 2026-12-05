"""Optional, single-worker GPU Space. Never contact the training server."""
import hashlib
import json
import os
from pathlib import Path
import re
import threading


ROOT = Path(__file__).resolve().parent
LOCK = threading.Lock()
MODEL = None
MAX_BODY = 16384


def verify(file, entry):
    if "bytes" in entry and file.stat().st_size != entry["bytes"]:
        raise ValueError("model file size mismatch")
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != entry["sha256"]:
        raise ValueError("model file integrity mismatch")


def targets():
    repository = os.environ.get("HUMANTALK_ADAPTER_ID", "")
    revision = os.environ.get("HUMANTALK_ADAPTER_REVISION", "")
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", repository) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("公开 adapter 仓库及固定提交尚未配置")
    return repository, revision


def load_model():
    repository, revision = targets()
    import torch
    from huggingface_hub import snapshot_download
    from humantalk_local import ModelRunner

    if not torch.cuda.is_available():
        raise ValueError("GPU not available")
    manifest = json.loads((ROOT / "model_manifest.json").read_text(encoding="utf-8"))
    if manifest["selected_checkpoint"] != 1704:
        raise ValueError("wrong checkpoint")
    base = manifest["base_model"]
    settings = {}
    for key, repo, commit in (("base_model", base["repository"], base["revision"]), ("adapter", repository, revision)):
        entries = manifest[key]["files"]
        folder = Path(snapshot_download(repo_id=repo, revision=commit, allow_patterns=[entry["name"] for entry in entries]))
        for entry in entries:
            verify(folder / entry["name"], entry)
        settings[key] = str(folder)
    for key, entry in manifest["runtime_assets"].items():
        file = ROOT / entry["name"]
        verify(file, entry)
        settings[key] = str(file)
    return ModelRunner({"model": settings, "runtime": {"device": "cuda", "max_sequence_length": 12288, "max_new_tokens": 4096}}, ROOT / "model_manifest.json")


def respond(start, status, data, mime="application/json"):
    body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    start(status, [("Content-Type", mime + "; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")])
    return [body]


def app(environ, start_response):
    global MODEL
    path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]
    if path in ("/", "/index.html") and method == "GET":
        return respond(start_response, "200 OK", (ROOT / "index.html").read_bytes(), "text/html")
    if path != "/api/polish" or method != "POST":
        return respond(start_response, "404 Not Found", {"error": "未找到接口。"})
    if environ.get("HTTP_SEC_FETCH_SITE") == "cross-site" or environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
        return respond(start_response, "403 Forbidden", {"error": "请从本 Space 的输入框提交。"})
    try:
        size = int(environ.get("CONTENT_LENGTH") or 0)
        if not 0 < size <= MAX_BODY:
            raise ValueError
        payload = json.loads(environ["wsgi.input"].read(size).decode())
        source = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(source, str) or not source.strip() or len(source) > 1200:
            raise ValueError
    except (ValueError, RecursionError):
        return respond(start_response, "400 Bad Request", {"error": "请输入不超过 1,200 字符的中文草稿。"})
    if not LOCK.acquire(blocking=False):
        return respond(start_response, "429 Too Many Requests", {"error": "GPU 正在处理另一份草稿，请稍后重试。"})
    try:
        if MODEL is None:
            MODEL = load_model()
        output = MODEL.polish(source)
        return respond(start_response, "200 OK", {"output": output, "checkpoint": 1704})
    except Exception:
        return respond(start_response, "503 Service Unavailable", {"error": "推理未完成。请检查权重配置、GPU 容量或生成长度；没有使用样本回放代替结果。"})
    finally:
        LOCK.release()
