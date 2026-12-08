"""Inference backends. Each one turns a draft chunk into the polished chunk.

Decoding is greedy by default; a positive ``temperature`` samples (used to retry a bad chunk).

- TransformersBackend: downloads the merged bf16 weights from Hugging Face and runs them with
  transformers (NVIDIA GPU, about 28 GB of memory).
- LlamaCppBackend: starts a local ``llama-server`` that downloads a GGUF from Hugging Face
  (Apple silicon, CPU, smaller GPUs).
- ServerBackend: talks to any OpenAI-compatible server you already run (vLLM, llama-server, Ollama).
"""
import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config
from .prompt import messages
from .tui import t

REPO = "zjunlp/HumanTalk"
DEFAULT_QUANT = "Q4_K_M"
MAX_NEW_TOKENS = 8192


class GenerationError(RuntimeError):
    pass


class TruncatedError(GenerationError):
    """The output reached the token limit before the model finished."""


class ServerUnreachable(RuntimeError):
    """The model server cannot be reached at all: not a problem of one chunk, so the whole run stops."""


def _truncated():
    return TruncatedError(t("输出在完成前达到长度上限；请用更小的 --max-chars 重试",
                            "the output hit the length limit before finishing; retry with a smaller --max-chars"))


def _max_new_tokens(n_input_tokens: int) -> int:
    # A polished chunk is about as long as the draft; leave generous room but stop runaway output.
    return min(MAX_NEW_TOKENS, 2 * n_input_tokens + 256)


class TransformersBackend:
    name = "transformers"

    def __init__(self, repo: str = REPO, device_map: str = "auto"):
        try:
            import torch
            from transformers import AutoTokenizer, Gemma4UnifiedForConditionalGeneration
        except ImportError as e:
            raise RuntimeError(t("transformers 运行方式需要额外的依赖：pip install -e '.[transformers]'（transformers>=5.23）",
                                 "the transformers backend needs extra dependencies: pip install -e '.[transformers]' "
                                 "(transformers>=5.23)")) from e
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(repo)
        self.model = Gemma4UnifiedForConditionalGeneration.from_pretrained(
            repo, dtype=torch.bfloat16, device_map=device_map
        ).eval()

    def generate(self, text: str, temperature: float = 0.0, on_text=None) -> str:
        """``on_text``, when given, is called with the text generated so far as it grows (used by the web
        preview). If it raises, generation stops and the exception propagates."""
        inputs = self.tok.apply_chat_template(
            messages(text), add_generation_prompt=True, enable_thinking=False,
            return_tensors="pt", return_dict=True,
        ).to(self.model.device)
        n_in = inputs["input_ids"].shape[1]
        limit = _max_new_tokens(n_in)
        sampling = dict(do_sample=True, temperature=temperature, top_p=0.95, top_k=0) if temperature > 0 else dict(do_sample=False)
        if on_text:
            out = self._generate_streaming(inputs, on_text, max_new_tokens=limit, **sampling)
        else:
            with self.torch.no_grad():
                out = self.model.generate(**inputs, max_new_tokens=limit, **sampling)
        new = out[0, n_in:]
        if len(new) >= limit and int(new[-1]) not in self._eos_ids():
            raise _truncated()
        return self.tok.decode(new, skip_special_tokens=True).strip()

    def _generate_streaming(self, inputs, on_text, **kw):
        from transformers import StoppingCriteria, StoppingCriteriaList, TextIteratorStreamer
        torch, stop, result = self.torch, threading.Event(), {}

        class _Stop(StoppingCriteria):
            def __call__(self, input_ids, scores, **_):
                return torch.full((input_ids.shape[0],), stop.is_set(), dtype=torch.bool, device=input_ids.device)

        streamer = TextIteratorStreamer(self.tok, skip_prompt=True, skip_special_tokens=True)

        def run():
            try:
                with torch.no_grad():
                    result["out"] = self.model.generate(**inputs, streamer=streamer,
                                                        stopping_criteria=StoppingCriteriaList([_Stop()]), **kw)
            except BaseException as e:  # surface it in the calling thread; end the stream so the loop below exits
                result["error"] = e
                streamer.end()

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        acc = ""
        try:
            for piece in streamer:
                acc += piece
                on_text(acc)
        finally:
            stop.set()  # a no-op when generation already finished; otherwise (on_text raised) stop it now
            worker.join()
        if "error" in result:
            raise result["error"]
        return result["out"]

    def _eos_ids(self) -> set[int]:
        eos = self.model.generation_config.eos_token_id
        return set(eos if isinstance(eos, list) else [eos])

    def close(self):
        pass


class ServerBackend:
    """Any OpenAI-compatible /v1/chat/completions endpoint."""

    name = "server"

    def __init__(self, base_url: str, model: str = "humantalk", api_key: str | None = None, timeout: float = 1800):
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/v1"):
            self.base_url = self.base_url[:-3]
        self.model = model
        self.api_key = api_key or os.environ.get("HUMANTALK_API_KEY")
        self.timeout = timeout
        # Ollama formats Gemma 4 with its built-in renderer, which thinks by default; the OpenAI-compatible
        # endpoint turns that off with reasoning_effort "none". Other servers are left untouched
        # (vLLM validates reasoning_effort, and our chat template already disables thinking).
        self.extra = {"reasoning_effort": "none"} if self._is_ollama() else {}

    def _is_ollama(self) -> bool:
        try:
            with _no_proxy_for_localhost(self.base_url):
                with urllib.request.urlopen(self.base_url + "/api/version", timeout=5) as r:
                    return r.status == 200 and "version" in json.load(r)
        except Exception:
            return False

    def generate(self, text: str, temperature: float = 0.0, on_text=None) -> str:
        """``on_text``, when given, streams the reply and is called with the text generated so far as it grows
        (used by the web preview). If it raises, the request is closed (which stops generation) and the
        exception propagates."""
        body = {
            "model": self.model,
            "messages": messages(text),
            "temperature": temperature,
            "max_tokens": _max_new_tokens(len(text) * 2),  # ~<=2 tokens per Chinese character
            **self.extra,
        }
        if on_text:
            body["stream"] = True
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.base_url + "/v1/chat/completions", json.dumps(body).encode(), headers)
        try:
            with _no_proxy_for_localhost(self.base_url):
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    if on_text:
                        content, finish = self._read_stream(r, on_text)
                    else:
                        choice = json.load(r)["choices"][0]
                        content, finish = choice["message"].get("content"), choice.get("finish_reason")
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors='replace')[:500]
            raise GenerationError(t(f"服务返回 HTTP {e.code}：{body}", f"server returned HTTP {e.code}: {body}")) from e
        except urllib.error.URLError as e:
            raise ServerUnreachable(t(f"无法连接模型服务 {self.base_url}/v1：{e.reason}",
                                      f"cannot reach the model server {self.base_url}/v1: {e.reason}")) from e
        except OSError as e:  # e.g. the connection dropped mid-answer
            raise ServerUnreachable(t(f"与模型服务的连接中断：{e}", f"the connection to the model server broke: {e}")) from e
        if finish == "length":
            raise _truncated()
        return (content or "").strip()

    @staticmethod
    def _read_stream(r, on_text) -> tuple[str, str | None]:
        """Read an OpenAI-style server-sent event stream; return (content, finish_reason)."""
        acc, finish = "", None
        for raw in r:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            event = json.loads(data)
            if event.get("error"):
                detail = json.dumps(event['error'], ensure_ascii=False)[:500]
                raise GenerationError(t(f"服务报错：{detail}", f"server error: {detail}"))
            for choice in event.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    acc += piece
                    on_text(acc)
                finish = choice.get("finish_reason") or finish
        return acc, finish

    def close(self):
        pass


class LlamaCppBackend(ServerBackend):
    """Starts ``llama-server`` in the background and talks to it over HTTP.

    With ``gguf=None`` llama-server downloads ``REPO:quant`` from Hugging Face on first use
    and caches it (see llama.cpp's ``-hf`` option).
    """

    name = "llamacpp"

    def __init__(self, repo: str = REPO, quant: str = DEFAULT_QUANT, gguf: str | None = None,
                 server_bin: str | None = None, ctx: int = 16384, extra_args: list[str] | None = None,
                 startup_timeout: float = 3600):
        exe = find_llama_server(server_bin)
        if not exe:
            raise RuntimeError(t("未找到 llama-server。请运行 humantalk install 安装，或自行安装 llama.cpp"
                                 "（macOS：brew install llama.cpp；其他系统：https://github.com/ggml-org/llama.cpp）后通过 --llama-server 指定路径。",
                                 "llama-server not found. Run `humantalk install` to set it up, or install llama.cpp yourself "
                                 "(macOS: brew install llama.cpp; others: https://github.com/ggml-org/llama.cpp) and pass --llama-server."))
        if not gguf and Path(repo).expanduser().is_dir():  # a local copy of the release: use its GGUF
            local = Path(repo).expanduser() / f"humantalk-12b-{quant}.gguf"
            if not local.is_file():
                have = ", ".join(sorted(p.name for p in local.parent.glob("*.gguf"))) or "none"
                raise RuntimeError(t(f"未找到 {local}（{local.parent} 中的 GGUF：{have}）；请用 --quant 选择",
                                     f"{local} not found (GGUF files in {local.parent}: {have}); pick one with --quant"))
            gguf = str(local)
        port = _free_port()
        model_args = ["-m", gguf] if gguf else ["-hf", f"{repo}:{quant}"]
        log_dir = config.cache_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / "llama-server.log"
        cmd = [exe, *model_args, "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx), "--jinja",
               *(extra_args or [])]
        try:
            self.proc = subprocess.Popen(cmd, stdout=open(self.log_path, "w"), stderr=subprocess.STDOUT)
        except OSError as e:
            raise RuntimeError(t(f"无法运行 llama-server（{exe}）：{e}。请重新运行 humantalk install，或通过 --llama-server 指定完整路径。",
                                 f"cannot run llama-server ({exe}): {e}. Rerun `humantalk install`, or pass "
                                 "--llama-server with the full path of the executable.")) from e
        atexit.register(self.close)
        super().__init__(f"http://127.0.0.1:{port}")
        if not gguf:
            print("[humantalk] " + t(f"正在启动 llama-server（首次运行会从 Hugging Face 下载 {repo}:{quant}；日志：{self.log_path}）",
                                     f"starting llama-server (the first run downloads {repo}:{quant} from Hugging Face; "
                                     f"log: {self.log_path})"), file=sys.stderr)
        self._wait_ready(startup_timeout)

    def _wait_ready(self, timeout: float):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                tail = self.log_path.read_text(errors="replace")[-2000:]
                raise RuntimeError(t(f"llama-server 启动失败（退出码 {self.proc.returncode}）：\n{tail}",
                                     f"llama-server failed to start (exit code {self.proc.returncode}):\n{tail}"))
            try:
                with _no_proxy_for_localhost(self.base_url):
                    with urllib.request.urlopen(self.base_url + "/health", timeout=5) as r:
                        if r.status == 200:
                            return
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(2)
        self.close()
        raise RuntimeError(t(f"llama-server 在 {timeout:.0f} 秒内未能就绪；日志：{self.log_path}",
                             f"llama-server was not ready within {timeout:.0f} s; log: {self.log_path}"))

    def close(self):
        proc = getattr(self, "proc", None)
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _no_proxy_for_localhost:
    """urllib honours http_proxy even for 127.0.0.1 unless no_proxy says otherwise."""

    def __init__(self, url: str):
        self.local = "://127.0.0.1" in url or "://localhost" in url
        self.saved = None

    def __enter__(self):
        if self.local:
            self.saved = os.environ.get("no_proxy")
            os.environ["no_proxy"] = ",".join(filter(None, [self.saved, "127.0.0.1", "localhost"]))

    def __exit__(self, *exc):
        if self.local:
            if self.saved is None:
                os.environ.pop("no_proxy", None)
            else:
                os.environ["no_proxy"] = self.saved


def find_llama_server(explicit: str | None = None) -> str | None:
    """--llama-server, $HUMANTALK_LLAMA_SERVER, PATH, the path saved by `humantalk install`, its download dir,
    or (Windows) where winget puts llama.cpp, which a terminal opened before the install has not got on PATH."""
    found = explicit or os.environ.get("HUMANTALK_LLAMA_SERVER") or shutil.which("llama-server")
    if found:
        return found
    saved = config.load().get("llama_server")
    if saved and (Path(saved).is_file() or shutil.which(saved)):
        return saved
    managed = config.cache_dir() / "llama.cpp"
    if managed.is_dir():
        for p in sorted(managed.rglob("*"), reverse=True):  # newest build tag first
            if p.name in ("llama-server", "llama-server.exe") and p.is_file():
                return str(p)
    if os.name == "nt":
        for p in winget_llama_server_candidates(os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles")):
            if p.is_file():
                return str(p)
    return None


def winget_llama_server_candidates(local_appdata: str | None, program_files: str | None) -> list[Path]:
    """Where `winget install ggml.llamacpp` leaves llama-server.exe (per-user and machine-wide installs)."""
    out = []
    for base in (Path(local_appdata) / "Microsoft" / "WinGet" if local_appdata else None,
                 Path(program_files) / "WinGet" if program_files else None):
        if base is None:
            continue
        out.append(base / "Links" / "llama-server.exe")
        packages = base / "Packages"
        if packages.is_dir():
            out += sorted(packages.glob("ggml.llamacpp*/**/llama-server.exe"), reverse=True)
    return out


def cuda_free_memory_gb() -> float:
    """Free memory summed over visible NVIDIA GPUs in GB, or 0 when torch/CUDA is unavailable."""
    try:
        import torch
    except ImportError:
        return 0.0
    if not torch.cuda.is_available():
        return 0.0
    return sum(torch.cuda.mem_get_info(i)[0] for i in range(torch.cuda.device_count())) / 1e9


def auto_backend(**kw):
    """Pick transformers when there is enough free GPU memory, otherwise llama.cpp."""
    if cuda_free_memory_gb() >= 28:
        return TransformersBackend(repo=kw.get("repo", REPO))
    if find_llama_server(kw.get("server_bin")):
        return LlamaCppBackend(**kw)
    raise RuntimeError(t(
        "未找到可用的运行方式。请运行 humantalk install 进行设置，或：\n"
        "  - GPU 空闲显存合计约 28 GB 以上：pip install -e '.[transformers]'\n"
        "  - macOS / CPU / 显存较小的 GPU：安装 llama.cpp（macOS：brew install llama.cpp）\n"
        "  - 已有 OpenAI 兼容服务：使用 --server-url",
        "no usable inference backend found. Run `humantalk install` to set one up, or:\n"
        "  - a GPU with about 28 GB of free memory in total: pip install -e '.[transformers]'\n"
        "  - macOS / CPU / smaller GPU: install llama.cpp (macOS: brew install llama.cpp)\n"
        "  - an OpenAI-compatible server you already run: use --server-url"))
