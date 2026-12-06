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
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config
from .prompt import messages

REPO = "WangHX2026/HumanTalk"
DEFAULT_QUANT = "Q4_K_M"
MAX_NEW_TOKENS = 8192


class GenerationError(RuntimeError):
    pass


TRUNCATED = "the output hit the length limit before finishing; retry with a smaller --max-chars"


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
            raise RuntimeError(
                "the transformers backend needs extra dependencies: pip install -e '.[transformers]' (transformers>=5.23)"
            ) from e
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(repo)
        self.model = Gemma4UnifiedForConditionalGeneration.from_pretrained(
            repo, dtype=torch.bfloat16, device_map=device_map
        ).eval()

    def generate(self, text: str, temperature: float = 0.0) -> str:
        inputs = self.tok.apply_chat_template(
            messages(text), add_generation_prompt=True, enable_thinking=False,
            return_tensors="pt", return_dict=True,
        ).to(self.model.device)
        n_in = inputs["input_ids"].shape[1]
        limit = _max_new_tokens(n_in)
        sampling = dict(do_sample=True, temperature=temperature, top_p=0.95, top_k=0) if temperature > 0 else dict(do_sample=False)
        with self.torch.no_grad():
            out = self.model.generate(**inputs, max_new_tokens=limit, **sampling)
        new = out[0, n_in:]
        if len(new) >= limit and int(new[-1]) not in self._eos_ids():
            raise GenerationError(TRUNCATED)
        return self.tok.decode(new, skip_special_tokens=True).strip()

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

    def generate(self, text: str, temperature: float = 0.0) -> str:
        body = {
            "model": self.model,
            "messages": messages(text),
            "temperature": temperature,
            "max_tokens": _max_new_tokens(len(text) * 2),  # ~<=2 tokens per Chinese character
            **self.extra,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.base_url + "/v1/chat/completions", json.dumps(body).encode(), headers)
        try:
            with _no_proxy_for_localhost(self.base_url):
                resp = json.load(urllib.request.urlopen(req, timeout=self.timeout))
        except urllib.error.HTTPError as e:
            raise GenerationError(f"server returned HTTP {e.code}: {e.read().decode(errors='replace')[:500]}") from e
        choice = resp["choices"][0]
        if choice.get("finish_reason") == "length":
            raise GenerationError(TRUNCATED)
        return (choice["message"].get("content") or "").strip()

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
            raise RuntimeError(
                "llama-server not found. Run `humantalk install` to set it up, or install llama.cpp yourself "
                "(macOS: brew install llama.cpp; others: https://github.com/ggml-org/llama.cpp) and pass --llama-server."
            )
        port = _free_port()
        model_args = ["-m", gguf] if gguf else ["-hf", f"{repo}:{quant}"]
        log_dir = config.cache_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / "llama-server.log"
        cmd = [exe, *model_args, "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx), "--jinja",
               *(extra_args or [])]
        self.proc = subprocess.Popen(cmd, stdout=open(self.log_path, "w"), stderr=subprocess.STDOUT)
        atexit.register(self.close)
        super().__init__(f"http://127.0.0.1:{port}")
        if not gguf:
            print(f"[humantalk] starting llama-server (the first run downloads {repo}:{quant} from Hugging Face; "
                  f"log: {self.log_path})", file=sys.stderr)
        self._wait_ready(startup_timeout)

    def _wait_ready(self, timeout: float):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                tail = self.log_path.read_text(errors="replace")[-2000:]
                raise RuntimeError(f"llama-server failed to start (exit code {self.proc.returncode}):\n{tail}")
            try:
                with _no_proxy_for_localhost(self.base_url):
                    with urllib.request.urlopen(self.base_url + "/health", timeout=5) as r:
                        if r.status == 200:
                            return
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(2)
        self.close()
        raise RuntimeError(f"llama-server was not ready within {timeout:.0f} s; log: {self.log_path}")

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
    """--llama-server, $HUMANTALK_LLAMA_SERVER, PATH, the path saved by `humantalk install`, or its download dir."""
    found = (explicit or os.environ.get("HUMANTALK_LLAMA_SERVER") or shutil.which("llama-server")
             or config.load().get("llama_server"))
    if found:
        return found
    managed = config.cache_dir() / "llama.cpp"
    if managed.is_dir():
        for p in sorted(managed.rglob("*"), reverse=True):  # newest build tag first
            if p.name in ("llama-server", "llama-server.exe") and p.is_file():
                return str(p)
    return None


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
    raise RuntimeError(
        "no usable inference backend found. Run `humantalk install` to set one up, or:\n"
        "  - NVIDIA GPU with about 28 GB of free memory in total: pip install -e '.[transformers]'\n"
        "  - macOS / CPU / smaller GPU: install llama.cpp (macOS: brew install llama.cpp)\n"
        "  - an OpenAI-compatible server you already run: use --server-url"
    )
