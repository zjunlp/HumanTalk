"""``humantalk install``: a setup wizard.

0. choose the language of the wizard (中文 / English); it is saved and used by the other commands too
1. scan the machine (OS, memory, NVIDIA GPUs, disk, tools already installed)
2. recommend a way to run the model and let the user choose (arrow keys, or numbers in a plain terminal)
3. install the programs that way needs (every command is shown and confirmed first)
4. get the model files: download them (Hugging Face or a mirror, into a directory of the user's choice) or use a
   local copy; the location is saved in the settings, so later runs load the model from there
5. start what needs starting (a local service, the Ollama server and model), then a self-test
6. optionally install the Skill for Claude Code / Codex

A failed step 3, 4 or 5 never moves on: the user can retry it, go back to step 2 and choose another way of running
the model, or quit (with --yes the wizard stops there). It ends with a summary of what worked. Exit code: 0 when
everything needed is in place, 1 when it stopped at a failed step, 130 when the user quits.

Standard library only, so it works right after ``pip install -e .``.
Non-interactive use (agents, scripts): ``humantalk install --yes --backend llamacpp --quant Q8_0 --agent none``.
"""
import contextlib
import importlib.metadata
import io
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, config, download, serve, tui
from .backends import REPO, _no_proxy_for_localhost, find_llama_server
from .prompt import SYSTEM_PROMPT
from .tui import t

QUANTS = {  # file size GB, recommended minimum memory GB
    "Q4_K_M": (7.4, 16), "Q6_K": (9.8, 16), "Q8_0": (12.7, 24), "bf16": (23.8, 32),
}
TRANSFORMERS_MIN_FREE_GB = 28
TRANSFORMERS_DEPS = ["torch>=2.6", "transformers>=5.23,<6", "accelerate>=1.10"]
OLLAMA_URL = "http://127.0.0.1:11434/v1"
WINGET_FLAGS = ["--exact", "--accept-source-agreements", "--accept-package-agreements"]
SELFTEST_IN = "本研究对64个样本进行了分析，结果。准确率提升明显，可能与数据分布的变化有关。"
STEPS = 6


def quant_note(q):
    return {"Q4_K_M": t("体积最小", "smallest"), "Q6_K": t("质量接近 Q8_0", "close to Q8_0"),
            "Q8_0": t("与 bf16 输出几乎一致", "nearly identical to bf16"), "bf16": t("无损", "lossless")}[q]


DEPLOY_OF = {"transformers": "local", "llamacpp": "local", "service": "service", "ollama": "service", "server": "remote"}


def deploy_label(d):
    return {"local": t("本机直接运行", "Run directly on this computer"),
            "service": t("本机常驻服务", "Resident local service"),
            "remote": t("连接已有服务", "Connect to an existing server")}[d]


def engine_label(backend, engine=None):
    if backend == "service":
        return "vLLM · bf16" if engine == "vllm" else "llama-server · GGUF"
    return {"transformers": "transformers · bf16", "llamacpp": "llama.cpp · GGUF", "ollama": "Ollama · GGUF",
            "server": ""}[backend]


def backend_label(backend, engine=None, quant=None):
    """Deployment · engine · model file, e.g. 本机常驻服务 · vLLM · bf16."""
    return " · ".join(x for x in (deploy_label(DEPLOY_OF[backend]), engine_label(backend, engine), quant) if x)


def failed_key(backend, engine=None):
    return f"service:{engine}" if backend == "service" else backend


def _shell(cmd) -> str:
    return subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)


class Wizard:
    """Prompts that honour --yes (take the recommended answer, but still say what was chosen) and --dry-run."""

    def __init__(self, a):
        self.a = a
        self.yes = a.yes
        self.dry = a.dry_run
        self.lang = "zh"
        self.results: dict[str, tuple[str, str]] = {}  # item -> (ok | warn | fail | skip, detail), for the summary
        self.saved: Path | None = None
        self.last_run = ""  # ok | failed | skipped: how the last command went
        self.service: dict | None = None  # the local service this wizard started, if any
        self.ollama_started = False  # whether this wizard started `ollama serve`
        self.backend: str | None = None  # the way of running chosen in step 2
        self.pip_index: str | None = None  # the Python package index chosen for pip / uv; asked once
        self.answers: dict[str, str] = {}  # question -> last answer, focused again when the user comes back
        self.replay = False  # restoring earlier answers silently (coming back with ←)
        self.latency: dict[str, dict] = {}  # network probes, kept so that going back does not probe again

    def ask(self, question, options, default, back=True, recommend=True):
        """options: (key, label[, hint[, warning]]). Returns the chosen key; ← raises tui.Back."""
        if self.replay:
            keys = [o[0] for o in options]
            key = self.answers[question] if self.answers.get(question) in keys else default
            tui.answered(tui.short_label(question), next(o[1] for o in options if o[0] == key))
            return key
        if self.yes:
            tui.answered(tui.short_label(question), next(o[1] for o in options if o[0] == default),
                         t("--yes：采用推荐项", "--yes: recommended"))
            return default
        key = tui.select(question, options, default, back=back, recommend=recommend, focus=self.answers.get(question))
        self.answers[question] = key
        return key

    def confirm(self, question, default=True, back=True):
        if self.yes:
            tui.answered(question, t("是", "Yes") if default else t("否", "No"), "--yes")
            return default
        return tui.confirm(question, default, back=back)

    def text(self, question, default=""):
        return default if self.yes else tui.text(question, default)

    def run(self, cmd, why) -> bool:
        """Show a command, confirm it, run it. Returns True on success."""
        print(f"  {tui.bold(why)}")
        print(f"    {tui.dim('$')} {tui.cyan(_shell(cmd))}")
        if self.dry:
            tui.say("info", tui.dim(t("演示模式，未执行", "dry run: not executed")))
            self.last_run = "ok"
            return True
        if not self.confirm(t("是否立即执行？", "Run this command now?")):
            tui.say("warn", t("已跳过。", "Skipped."))
            self.last_run = "skipped"
            return False
        print(tui.dim("  ┌─ " + t(f"{Path(cmd[0]).name} 的输出", f"output of {Path(cmd[0]).name}")))
        tui.dirty()
        try:
            code = subprocess.run(cmd).returncode
        except OSError as e:
            tui.say("fail", t(f"无法运行 {cmd[0]}：{e}", f"cannot run {cmd[0]}: {e}"))
            self.last_run = "failed"
            return False
        print(tui.dim("  └─ " + t(f"执行结束（退出码 {code}）", f"done (exit code {code})")))
        self.last_run = "ok" if code == 0 else "failed"
        return code == 0

    def record(self, item, status, detail):
        self.results[item] = (status, detail)  # a retry replaces the earlier result of the same item


# ---------------------------------------------------------------- 0. language
def choose_language(w):
    """Step 0. The choice is saved with the settings, so every command speaks the same language."""
    a = w.a
    default = a.lang or config.load().get("lang") or tui.detect_lang()
    _enter(w, 0, "选择语言 / Choose language")
    names = {"zh": "中文", "en": "English"}
    if a.lang or w.yes:  # the step title says what this is; no separate question line
        lang = a.lang or default
        tui.answered("", names[lang], "--lang" if a.lang else "--yes")
    else:
        lang = tui.select("", [("zh", names["zh"]), ("en", names["en"])], default, back=False, recommend=False)
    tui.set_lang(lang)
    w.lang = lang
    if not w.dry:  # saved at once: every command speaks this language from now on, even if setup stops early
        cfg = config.load()
        if cfg.get("lang") != lang:
            config.save({**cfg, "lang": lang})


# ---------------------------------------------------------------- 1. scan
def _ram_gb():
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 ** 2
        if sys.platform == "darwin":
            return int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True)) / 1024 ** 3
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS(); m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024 ** 3
    except Exception:
        pass
    return 0.0


def _nvidia_gpus():
    """[(name, total_gb, free_gb)] from nvidia-smi, honouring CUDA_VISIBLE_DEVICES."""
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.check_output(["nvidia-smi", "--query-gpu=index,name,memory.total,memory.free",
                                       "--format=csv,noheader,nounits"], text=True, timeout=15)
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        idx, name, total, free = [x.strip() for x in line.split(",")]
        gpus.append((idx, name, float(total) / 1024, float(free) / 1024))
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible is not None:
        keep = {v.strip() for v in visible.split(",") if v.strip()}
        gpus = [g for g in gpus if g[0] in keep]
    return [(n, t_, f) for _, n, t_, f in gpus]


def _amd_gpus():
    """[(name, total_gb, free_gb)] from rocm-smi (AMD GPUs; PyTorch and vLLM use them through ROCm)."""
    if not shutil.which("rocm-smi"):
        return []
    try:
        out = subprocess.check_output(["rocm-smi", "--showmeminfo", "vram", "--showproductname", "--json"],
                                      text=True, timeout=15)
        cards = json.loads(out)
    except Exception:
        return []
    gpus = []
    for card in cards.values():
        if not isinstance(card, dict):
            continue
        try:
            total = int(card.get("VRAM Total Memory (B)", 0)) / 1e9
            used = int(card.get("VRAM Total Used Memory (B)", 0)) / 1e9
        except ValueError:
            continue
        name = card.get("Card Series") or card.get("Card series") or card.get("Card model") or "AMD GPU"
        gpus.append((name, total, total - used))
    return gpus


def _pkg(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _disk_free_gb():
    return download.free_gb(download.default_dir())


def _agent_homes():
    from .cli import _agent_homes as homes
    return homes()


def scan():
    info = {
        "os": platform.system(), "arch": platform.machine().lower(), "python": platform.python_version(),
        "ram_gb": _ram_gb(), "gpus": _nvidia_gpus() or _amd_gpus(), "disk_gb": _disk_free_gb(),
        "torch": _pkg("torch"), "transformers": _pkg("transformers"),
        "llama_server": find_llama_server(), "brew": shutil.which("brew"), "winget": shutil.which("winget"),
        "ollama": find_ollama(),
        "agents": [k for k, h in _agent_homes().items() if h.is_dir()],
    }
    info["apple_silicon"] = info["os"] == "Darwin" and info["arch"] in ("arm64", "aarch64")
    info["gpu_free_gb"] = sum(g[2] for g in info["gpus"])
    return info


def show_scan(info):
    yes, no = tui.green(tui.SYM["ok"]), tui.dim(tui.SYM["fail"])
    low = "" if info["ram_gb"] >= 16 else "  " + tui.yellow(t("低于 16 GB，不建议运行", "under 16 GB: not recommended"))
    rows = [(t("系统", "System"), f"{info['os']} {info['arch']} · Python {info['python']}"),
            (t("内存", "Memory"), f"{info['ram_gb']:.0f} GB" + low)]
    if info["gpus"]:
        names = {}
        for n, _, _ in info["gpus"]:
            names[n] = names.get(n, 0) + 1
        desc = t("、", ", ").join(f"{c} × {n}" for n, c in names.items())
        rows.append(("GPU", t(f"{desc}；空闲显存合计 {info['gpu_free_gb']:.0f} GB",
                              f"{desc}; {info['gpu_free_gb']:.0f} GB free in total")))
    elif info["apple_silicon"]:
        rows.append(("GPU", t("Apple Silicon（统一内存，可供 llama.cpp 加速）", "Apple Silicon (unified memory, used by llama.cpp)")))
    else:
        rows.append(("GPU", t("未检测到独立 GPU", "no discrete GPU found")))
    rows.append((t("磁盘", "Disk"), t(f"模型目录所在磁盘可用 {info['disk_gb']:.0f} GB",
                                       f"{info['disk_gb']:.0f} GB free where models are stored")))
    tf = info["transformers"]
    rows.append((t("已安装", "Installed"),
                 f"transformers {yes + ' ' + tf if tf else no}    llama-server {yes if info['llama_server'] else no}"
                 f"    Ollama {yes if info['ollama'] else no}"))
    agents = info["agents"]
    rows.append((t("智能体", "Agents"),
                 f"Claude Code {yes if 'claude' in agents else no}    Codex {yes if 'codex' in agents else no}"))
    col = max(tui.width(k) for k, _ in rows) + 3
    tui.panel(t("本机环境", "This computer"), [tui.dim(tui.pad(k, col)) + v for k, v in rows])


# ---------------------------------------------------------------- 2. choose
def recommend(info):
    """The engine for running directly: transformers when a GPU has room for the bf16 weights (not on Apple
    Silicon, where llama.cpp's Metal backend is the better fit), otherwise llama.cpp with a GGUF sized to memory."""
    if info["gpu_free_gb"] >= TRANSFORMERS_MIN_FREE_GB and not info["apple_silicon"]:
        return "transformers", None
    return "llamacpp", ("Q8_0" if info["ram_gb"] >= 24 else "Q4_K_M")


def _pick(w, question, opts, default, failed):
    """Ask, marking options that failed earlier and steering the recommendation away from them."""
    opts = [(k, label, hint, t("；", "; ").join(x for x in (failed.get(fk), warning) if x))
            for k, label, hint, warning, fk in opts]
    keys = [o[0] for o in opts]
    bad = {o[0] for o in opts if o[3]}
    if default in bad:
        default = next((k for k in keys if k not in bad), default)
    return w.ask(question, opts, default)


def _questions(levels, w=None, resume=False):
    """Run a sequence of questions; ← on one returns to the last earlier one that was actually asked (levels
    answered by command-line flags are skipped). ← on the first asked question propagates tui.Back.

    ``resume``: the user came back to this group with ←, so restore the earlier answers silently and ask only
    the last question again."""
    asked, i, marks = [], 0, {}
    if resume and w is not None:
        w.replay = True
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # which levels ask a question at all
                probe = [n for n, level in enumerate(levels) if level()]
            for n in range(probe[-1] if probe else 0):  # show the earlier answers again, then ask the last one
                marks[n] = tui.mark()
                if levels[n]():
                    asked.append(n)
        finally:
            w.replay = False
        if not probe:
            return
        i = probe[-1]
    while i < len(levels):
        marks[i] = tui.mark()
        try:
            if levels[i]():
                asked.append(i)
            i += 1
        except tui.Back:
            earlier = [n for n in asked if n < i]
            if not earlier:
                raise
            i = earlier[-1]
            asked = [n for n in asked if n < i]
            if not tui.erase_to(marks[i]):  # what was printed since cannot be erased reliably
                print(tui.dim("  " + t("↩ 返回上一题", "↩ back to the previous question")))


def choose(w, info, use_flags=True, failed=None, resume=False):
    """Step 2, in three levels: the deployment (run directly / a resident local service / an existing server),
    then the inference engine available for it, then the GGUF file where the engine uses one.
    Returns (backend, quant, engine). ``use_flags``: honour --backend / --engine / --quant (first round only; after
    going back to this step the user chooses again). ``failed``: failed_key -> why it failed earlier."""
    failed = failed or {}
    a = w.a
    if a.quant and a.quant not in QUANTS:
        sys.exit("[humantalk] " + t(f"错误：未知的 --quant {a.quant}；可选 {', '.join(QUANTS)}",
                                    f"error: unknown --quant {a.quant}; choose from {', '.join(QUANTS)}"))
    ram, gpu_free = info["ram_gb"], info["gpu_free_gb"]
    rec, rec_quant = recommend(info)
    vllm_gpu = serve.best_gpu() if info["os"] == "Linux" else None
    no_gpu = (t(f"本机 GPU 空闲显存仅 {gpu_free:.0f} GB", f"only {gpu_free:.0f} GB of GPU memory free") if info["gpus"]
              else t("未检测到可用的 GPU", "no usable GPU found"))
    low_ram = "" if ram >= 16 else t(f"本机内存仅 {ram:.0f} GB", f"only {ram:.0f} GB of memory here")

    flag_backend = a.backend if use_flags else None
    flag_engine = a.engine if use_flags and flag_backend == "service" else None
    flag_quant = a.quant if use_flags else None
    deploy = backend = engine = quant = None

    def level_deploy():
        nonlocal deploy
        if flag_backend:
            deploy = DEPLOY_OF[flag_backend]
            tui.answered(t("部署方式", "Deployment"), deploy_label(deploy), "--backend")
            return False
        deploy = _pick(w, t("请选择部署方式", "Select the deployment mode"), [
            ("local", deploy_label("local"),
             t("每次润色时加载模型，结束后释放资源；适合偶尔使用", "loads the model for each run, then frees it; suits occasional use"),
             "", None),
            ("service", deploy_label("service"),
             t("模型常驻后台，润色即时响应；适合频繁使用或供智能体调用",
               "keeps the model loaded for instant responses; suits frequent use and agents"), "", None),
            ("remote", deploy_label("remote"),
             t("模型运行在其他机器或已部署的 OpenAI 兼容服务上", "the model runs elsewhere, behind an OpenAI-compatible API"),
             failed.get("server", ""), None),
        ], "local", {})
        return True

    def level_engine():
        nonlocal backend, engine
        backend, engine = flag_backend, flag_engine
        if deploy == "remote":
            backend = "server"
            return False
        if backend in ("transformers", "llamacpp", "ollama"):
            tui.answered(t("推理引擎", "Inference engine"), engine_label(backend), "--backend")
            return False
        if backend == "service" and engine:
            tui.answered(t("推理引擎", "Inference engine"), engine_label(backend, engine), "--engine")
            return False
        if deploy == "local":
            backend = _pick(w, t("请选择推理引擎", "Select the inference engine"), [
                ("transformers", "transformers · bf16",
                 t(f"需 GPU 空闲显存 ≥ {TRANSFORMERS_MIN_FREE_GB} GB（NVIDIA CUDA 或 AMD ROCm）；输出质量最佳",
                   f"needs ≥ {TRANSFORMERS_MIN_FREE_GB} GB of free GPU memory (NVIDIA CUDA or AMD ROCm); best quality"),
                 "" if gpu_free >= TRANSFORMERS_MIN_FREE_GB else no_gpu, "transformers"),
                ("llamacpp", "llama.cpp · GGUF",
                 t("支持 CPU、Apple Silicon 及各类 GPU；内存 ≥ 16 GB；提供多种量化版本",
                   "runs on CPU, Apple Silicon and most GPUs; 16 GB of memory or more; several quantizations"),
                 low_ram, "llamacpp"),
            ], rec, failed)
            return True
        vllm_warn = (t("仅支持 Linux", "Linux only") if info["os"] != "Linux" else
                     "" if vllm_gpu else t(f"未检测到空闲显存 ≥ {serve.VLLM_MIN_FREE_GB} GB 的 GPU",
                                           f"no GPU with ≥ {serve.VLLM_MIN_FREE_GB} GB free"))
        where = (t(f"；将使用 GPU {vllm_gpu[0]}（空闲 {vllm_gpu[2]:.0f} GB）", f"; would use GPU {vllm_gpu[0]} ({vllm_gpu[2]:.0f} GB free)")
                 if vllm_gpu else "")
        opts = [("vllm", "vLLM · bf16",
                 t(f"Linux，单张 GPU 空闲显存 ≥ {serve.VLLM_MIN_FREE_GB} GB；响应最快",
                   f"Linux, one GPU with ≥ {serve.VLLM_MIN_FREE_GB} GB free; fastest") + where, vllm_warn, "service:vllm"),
                ("llamacpp", "llama-server · GGUF",
                 t("llama.cpp 的服务模式；支持 CPU、Apple Silicon 及各类 GPU", "llama.cpp as a server; CPU, Apple Silicon and most GPUs"),
                 low_ram, "service:llamacpp")]
        if backend is None:
            opts.append(("ollama", "Ollama · GGUF",
                         t("由 Ollama 管理模型与服务；未安装时由安装向导完成安装",
                           "Ollama manages the model and the server; the wizard installs it if needed")
                         + (t("（本机已安装）", " (installed here)") if info["ollama"] else ""), low_ram, "ollama"))
        choice = _pick(w, t("请选择推理引擎", "Select the inference engine"), opts, "vllm" if vllm_gpu else "llamacpp", failed)
        backend, engine = ("ollama", None) if choice == "ollama" else ("service", choice)
        return True

    def level_quant():
        nonlocal quant
        quant = flag_quant
        if not (backend in ("llamacpp", "ollama") or engine == "llamacpp"):
            quant = None
            return False
        if quant:
            tui.answered(t("模型文件", "Model file"), quant, "--quant")
            return False
        default = rec_quant or ("Q8_0" if ram >= 24 else "Q4_K_M")
        quant = w.ask(t("请选择模型文件", "Select the model file"), [
            (q, q, t(f"{size:>4} GB · 建议内存 ≥ {need} GB · {quant_note(q)}",
                     f"{size:>4} GB · {need} GB of memory or more · {quant_note(q)}"),
             "" if ram >= need else t(f"本机内存仅 {ram:.0f} GB", f"only {ram:.0f} GB of memory here"))
            for q, (size, need) in QUANTS.items()], default)
        return True

    _questions([level_deploy, level_engine, level_quant], w, resume)

    if backend == "transformers" and gpu_free < TRANSFORMERS_MIN_FREE_GB:
        tui.say("warn", t(f"本机 GPU 空闲显存不足 {TRANSFORMERS_MIN_FREE_GB} GB，transformers 可能无法运行。",
                          f"less than {TRANSFORMERS_MIN_FREE_GB} GB of GPU memory is free; transformers may not run."))
    if quant and ram and ram < QUANTS[quant][1]:
        tui.say("warn", t(f"{quant} 建议内存 ≥ {QUANTS[quant][1]} GB，本机只有 {ram:.0f} GB；运行可能较慢或失败。",
                          f"{quant} wants {QUANTS[quant][1]} GB of memory and this computer has {ram:.0f} GB; "
                          "it may be slow or fail."))
    return backend, quant, engine


# ---------------------------------------------------------------- 3. install: helpers
def refresh_windows_path():
    """winget writes the new PATH to the registry; this process (and its terminal) still has the old one."""
    if os.name != "nt":
        return
    try:
        import winreg
    except ImportError:
        return
    parts = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                value, _ = winreg.QueryValueEx(k, "Path")
                parts += os.path.expandvars(value).split(os.pathsep)
        except OSError:
            pass
    current = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys(p for p in current + parts if p))


def _open(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "humantalk-installer", **(headers or {})})
    return urllib.request.urlopen(req, timeout=60)


def _download(url, dest: Path, label):
    """Download one file with a progress bar; an interrupted download is resumed next time."""
    bar = tui.Progress(label)

    def retry(i, n, err):
        tui.clear_line()
        tui.say("warn", t(f"网络连接中断（{err}），正在自动重试（{i}/{n}）……", f"connection dropped ({err}); retrying {i}/{n}…"))
    download.download_file(url, dest, bar.update, retry)
    bar.finish()


def _unpack(archive: Path, root: Path):
    """Unpack .zip / .tar.gz / .tgz / .tar.zst into ``root``."""
    name = archive.name
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(root)
        return
    if name.endswith(".zst"):  # Python reads zstd only from 3.14: decompress with the zstd program first
        tar = archive.with_suffix("")
        zstd = shutil.which("zstd") or shutil.which("unzstd")
        subprocess.run([zstd, "-d", "-q", "-f", str(archive), "-o", str(tar)], check=True)
        archive = tar
    with tarfile.open(archive) as tf:
        if sys.version_info >= (3, 12):
            tf.extractall(root, filter="data")
        else:
            tf.extractall(root)
    if archive.suffix == ".tar":
        archive.unlink()


def _github_asset(repo: str, match, latest_only: bool = False):
    """(release tag, asset) of the newest release of ``repo`` with an asset where ``match(name)``."""
    url = (f"https://api.github.com/repos/{repo}/releases/latest" if latest_only
           else f"https://api.github.com/repos/{repo}/releases?per_page=10")
    with _open(url) as r:
        data = json.load(r)
    for rel in ([data] if latest_only else data):
        asset = next((x for x in rel.get("assets", []) if match(x["name"])), None)
        if asset:
            return rel["tag_name"], asset
    return None, None


def _ask_exe_path(w, names: tuple, what: str):
    """Ask for an executable (or the folder it is in); returns its absolute path or None."""
    for _ in range(3):
        raw = w.text(t(f"{what} 的路径（可将文件或其所在文件夹拖入终端）",
                       f"path to {what} (you can drag the file or its folder into the terminal)"))
        p = raw.strip().strip('"').strip("'")
        if os.name != "nt":
            p = p.replace("\\ ", " ")
        if not p:
            return None
        path = Path(p).expanduser()
        if path.is_dir():
            path = next((q for q in path.rglob("*") if q.name in names and q.is_file()), path)
        if path.is_file():
            exe = str(path.resolve())
            tui.say("ok", t(f"使用 {exe}", f"using {exe}"))
            return exe
        tui.say("warn", t(f"未找到 {p}，请重新输入（直接按回车键放弃）。", f"{p} not found; try again (Enter alone gives up)."))
    return None


# ---------------------------------------------------------------- 3. install: llama.cpp
def _llamacpp_asset_suffix(info):
    arch = "arm64" if info["arch"] in ("arm64", "aarch64") else "x64"
    if info["os"] == "Darwin":
        return f"-bin-macos-{arch}.tar.gz"
    if info["os"] == "Windows":
        return f"-bin-win-cpu-{arch}.zip"
    return f"-bin-ubuntu-{arch}.tar.gz"


def fetch_llamacpp(w, info):
    """Download a prebuilt llama.cpp (CPU build) from GitHub into the HumanTalk cache."""
    suffix = _llamacpp_asset_suffix(info)
    if w.dry:
        tui.say("info", tui.dim(t(f"演示模式：将从 GitHub 下载 llama.cpp 预编译包（*{suffix}）",
                                  f"dry run: would download the prebuilt llama.cpp (*{suffix}) from GitHub")))
        return "llama-server"
    try:
        with tui.Spinner(t("正在查询 llama.cpp 的最新版本", "Looking up the latest llama.cpp release")):
            tag, asset = _github_asset("ggml-org/llama.cpp", lambda n: n.startswith("llama-") and n.endswith(suffix))
        if not asset:
            tui.say("fail", t(f"未找到适用于本机的预编译包（*{suffix}）。", f"no prebuilt package for this computer (*{suffix})."))
            return None
        root = config.cache_dir() / "llama.cpp" / tag
        root.mkdir(parents=True, exist_ok=True)
        archive = root / asset["name"]
        _download(asset["browser_download_url"], archive, asset["name"])
        with tui.Spinner(t("正在解压", "Unpacking")):
            _unpack(archive, root)
        archive.unlink(missing_ok=True)
    except Exception as e:
        tui.say("fail", t(f"下载 llama.cpp 失败：{e}", f"could not download llama.cpp: {e}"))
        tui.say("info", t(f"如无法联网，可从 https://github.com/ggml-org/llama.cpp/releases 手动下载 *{suffix}，"
                          "解压后选择“已安装，手动指定路径”。",
                          f"Without network access, download *{suffix} from https://github.com/ggml-org/llama.cpp/releases "
                          "by hand, unpack it and choose “give the path”."))
        return None
    exe = next((p for p in root.rglob("*") if p.name in ("llama-server", "llama-server.exe") and p.is_file()), None)
    if not exe:
        tui.say("fail", t(f"解压后未找到 llama-server（{root}）。", f"llama-server is not in the package ({root})."))
        return None
    exe.chmod(exe.stat().st_mode | 0o111)
    tui.say("ok", t(f"已安装 llama-server：{exe}", f"installed llama-server: {exe}"))
    return str(exe)


def _llamacpp_other_ways(w, info):
    cache = config.cache_dir() / "llama.cpp"
    failed = False
    while True:
        choice = w.ask(t("请选择 llama-server 的安装方式", "Select how to install llama-server"), [
            ("download", t("重新下载", "Download again") if failed else t("从 GitHub 下载预编译包", "Download the prebuilt package from GitHub"),
             t(f"官方 CPU 版本，安装至 {cache}", f"official CPU build, into {cache}")),
            ("path", t("已安装，手动指定路径", "Already installed: specify the path"),
             t("llama-server 可执行文件的位置", "where the llama-server executable is")),
            ("skip", t("以上方式均不适用", "None of the above"), t("返回后可重试，或更换运行方式", "return to retry or choose another way to run")),
        ], "download")
        if choice == "download":
            exe = fetch_llamacpp(w, info)
            if exe or w.yes:
                return exe
            failed = True
        elif choice == "path":
            exe = _ask_exe_path(w, ("llama-server.exe", "llama-server"), "llama-server")
            if exe:
                return exe
        else:
            return None


def locate_llama_server():
    refresh_windows_path()
    return find_llama_server()


def install_llamacpp(w, info):
    if info["llama_server"]:
        tui.say("ok", t(f"已有 llama-server：{info['llama_server']}", f"llama-server is installed: {info['llama_server']}"))
        return info["llama_server"]
    if info["os"] == "Darwin" and info["brew"]:
        tool, cmd = "Homebrew", ["brew", "install", "llama.cpp"]
    elif info["os"] == "Windows" and info["winget"]:
        tool, cmd = "winget", ["winget", "install", "--id", "ggml.llamacpp", *WINGET_FLAGS]
    else:
        tool = cmd = None
    if tool:
        w.run(cmd, t(f"使用 {tool} 安装 llama.cpp", f"Install llama.cpp with {tool}"))
        if w.dry:
            return "llama-server"
        exe = locate_llama_server() if w.last_run != "skipped" else None
        if exe:
            if w.last_run == "failed":
                tui.say("info", t(f"{tool} 报告了错误，但本机已安装 llama.cpp（可能为此前安装），可忽略该错误。",
                                  f"{tool} reported an error, but llama.cpp is already installed on this computer; "
                                  "the error can be ignored."))
            tui.say("ok", t(f"已找到 llama-server：{exe}", f"found llama-server: {exe}"))
            return exe
        if w.last_run == "ok":
            tui.say("warn", t(f"{tool} 已执行完毕，但未找到 llama-server。请选择其他安装方式：",
                              f"{tool} finished, but llama-server cannot be found. Please choose another installation method:"))
    else:
        tui.say("info", t("本机尚未安装 llama-server。", "llama-server is not installed on this computer."))
    return _llamacpp_other_ways(w, info)


# ---------------------------------------------------------------- 3. install: Python packages (transformers, vLLM)
PYPI_INDEXES = {  # official PyPI, then mirrors commonly used from mainland China (all carry vLLM)
    "official": "https://pypi.org/simple",
    "tuna": "https://pypi.tuna.tsinghua.edu.cn/simple",
    "aliyun": "https://mirrors.aliyun.com/pypi/simple",
    "tencent": "https://mirrors.cloud.tencent.com/pypi/simple",
    "huawei": "https://repo.huaweicloud.com/repository/pypi/simple",
}


def pypi_label(k):
    return {"official": t("官方 PyPI", "Official PyPI"), "tuna": t("清华大学镜像", "Tsinghua University mirror"),
            "aliyun": t("阿里云镜像", "Alibaba Cloud mirror"), "tencent": t("腾讯云镜像", "Tencent Cloud mirror"),
            "huawei": t("华为云镜像", "Huawei Cloud mirror")}[k]


def _configured_index() -> str | None:
    """A package index the user already set up for pip / uv, if any."""
    for var in ("PIP_INDEX_URL", "UV_INDEX_URL", "UV_DEFAULT_INDEX"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        out = subprocess.run([sys.executable, "-m", "pip", "config", "list"], capture_output=True, text=True,
                             timeout=20).stdout
    except Exception:
        return None
    m = re.search(r"index-url\s*=\s*'?([^'\s]+)", out)
    return m.group(1) if m else None


def pip_index(w) -> str:
    """Where pip / uv download packages from: official PyPI, a mirror, or what is already configured.
    Asked once per wizard, only when something is about to be installed. Returns the index URL."""
    if w.pip_index is not None:
        return w.pip_index
    if w.a.pypi:
        tui.answered(t("Python 软件源", "Python package index"), pypi_label(w.a.pypi), "--pypi")
        w.pip_index = PYPI_INDEXES[w.a.pypi]
        return w.pip_index
    configured = _configured_index()
    if "pypi" not in w.latency:
        with tui.Spinner(t("正在测试各 Python 软件源的连接速度", "Testing the connection to the Python package indexes")):
            w.latency["pypi"] = download.probe_urls({k: f"{url}/pip/" for k, url in PYPI_INDEXES.items()})
    latency = w.latency["pypi"]

    def note(k):
        return "" if latency[k] is None else t(f" · 响应 {latency[k] * 1000:.0f} ms", f" · {latency[k] * 1000:.0f} ms")
    opts = [("keep", t("保持现有设置", "Keep your current setting"), configured)] if configured else []
    for key, url in PYPI_INDEXES.items():
        host = url.split("/")[2]
        where = host if key == "official" else host + t(" · 中国大陆镜像", " · mirror in mainland China")
        opts.append((key, pypi_label(key), where + note(key), t("无法连接", "unreachable") if latency[key] is None else ""))
    reachable = sorted((v, k) for k, v in latency.items() if v is not None)
    default = "keep" if configured else (reachable[0][1] if reachable else "official")
    choice = w.ask(t("请选择 Python 软件源", "Select the Python package index"), opts, default)
    # "keep" still passes the URL on: uv does not read pip's settings (PIP_INDEX_URL, pip.conf).
    w.pip_index = configured if choice == "keep" else PYPI_INDEXES[choice]
    return w.pip_index


def _index_args(url: str, uv: bool) -> list[str]:
    return ([] if not url else ["--index-url", url] if uv else ["-i", url])


def install_transformers(w, info):
    tf = info["transformers"]
    if info["torch"] and tf and tuple(int(x) for x in re.findall(r"\d+", tf)[:2]) >= (5, 23):
        tui.say("ok", t(f"已满足：torch {info['torch']}，transformers {tf}",
                        f"already installed: torch {info['torch']}, transformers {tf}"))
        return True
    index = pip_index(w)
    return w.run([sys.executable, "-m", "pip", "install", *_index_args(index, False), *TRANSFORMERS_DEPS],
                 t("安装 transformers 依赖", "Install the transformers dependencies"))


VLLM_REQ = "vllm>=" + ".".join(map(str, serve.VLLM_MIN_VERSION))


def install_vllm(w):
    """vLLM in its own virtual environment: it pins its own torch and transformers, which must not replace the
    user's (and a vLLM sharing an environment with a newer transformers often fails to start)."""
    if w.a.vllm:
        tui.answered("vLLM", w.a.vllm, "--vllm")
        return w.a.vllm
    exe = serve.find_vllm()
    if exe and serve.is_managed_vllm(exe):
        tui.say("ok", t(f"已有 vLLM：{exe}", f"vLLM is installed: {exe}"))
        return exe
    if exe:
        with tui.Spinner(t("正在检查本机已有的 vLLM", "Checking the vLLM already on this computer")):
            v, tf = serve.vllm_versions(exe)
        too_old = serve.version_tuple(v) < serve.VLLM_MIN_VERSION
        found = f"vLLM {v or '?'} · transformers {tf or '?'}"
        choice = w.ask(t(f"检测到本机已安装 vLLM（{exe}），是否使用？", f"vLLM is already installed ({exe}). Use it?"), [
            ("venv", t("安装独立的 vLLM", "Install a separate vLLM"),
             t(f"安装至 {serve.vllm_venv()}，不受当前环境依赖版本的影响",
               f"into {serve.vllm_venv()}, unaffected by this environment's package versions")),
            ("existing", t("使用已安装的 vLLM", "Use the existing vLLM"), found,
             t(f"版本过旧，需要 ≥ {VLLM_REQ[6:]}", f"too old: {VLLM_REQ[6:]} or newer is needed") if too_old else ""),
        ], "venv" if too_old else "existing")
        if choice == "existing":
            return exe
    venv = serve.vllm_venv()
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    tui.say("info", t(f"vLLM 将安装到独立的虚拟环境 {venv}，不影响当前 Python 环境；需下载数 GB（含 PyTorch）。",
                      f"vLLM goes into its own virtual environment {venv}, leaving your Python environment alone; "
                      "this downloads a few GB (PyTorch included)."))
    uv = shutil.which("uv")
    index = pip_index(w)
    steps = []
    if not py.is_file():  # the current Python, so uv does not have to download one (slow from mainland China)
        steps.append(([uv, "venv", str(venv), "--python", sys.executable] if uv else [sys.executable, "-m", "venv", str(venv)],
                      t("创建虚拟环境", "Create the virtual environment")))
    steps.append(([uv, "pip", "install", "--python", str(py), *_index_args(index, True), VLLM_REQ] if uv
                  else [str(py), "-m", "pip", "install", *_index_args(index, False), VLLM_REQ],
                  t("安装 vLLM", "Install vLLM") + (t("（使用 uv，速度更快）", " (with uv, faster)") if uv else "")))
    for cmd, why in steps:
        if not w.run(cmd, why):
            return None
    if w.dry:
        return "vllm"
    exe = serve.find_vllm()
    if not exe:
        tui.say("fail", t(f"安装已完成，但在 {venv} 中未找到 vllm 命令。", f"installed, but there is no vllm command in {venv}."))
    return exe


# ---------------------------------------------------------------- 3. install: Ollama
OLLAMA_ASSETS = {("Darwin", "arm64"): "ollama-darwin.tgz", ("Darwin", "x64"): "ollama-darwin.tgz",
                 ("Linux", "x64"): "ollama-linux-amd64.tar.zst", ("Linux", "arm64"): "ollama-linux-arm64.tar.zst",
                 ("Windows", "x64"): "ollama-windows-amd64.zip", ("Windows", "arm64"): "ollama-windows-arm64.zip"}


def ollama_dir() -> Path:
    return config.cache_dir() / "ollama"


def find_ollama():
    """On PATH, in the usual install places, or the portable build `humantalk install` downloaded."""
    found = shutil.which("ollama")
    if found:
        return found
    candidates = []
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama" / "ollama.exe")
    if sys.platform == "darwin":
        candidates.append(Path("/Applications/Ollama.app/Contents/Resources/ollama"))
    if ollama_dir().is_dir():
        candidates += sorted((p for p in ollama_dir().rglob("*") if p.name in ("ollama", "ollama.exe")), reverse=True)
    return next((str(p) for p in candidates if p.is_file()), None)


def _ollama_asset(info):
    arch = "arm64" if info["arch"] in ("arm64", "aarch64") else "x64"
    name = OLLAMA_ASSETS.get((info["os"], arch))
    if name and name.endswith(".zst") and not (shutil.which("zstd") or shutil.which("unzstd")):
        return None  # cannot unpack it here
    return name


def fetch_ollama(w, info):
    """Download the portable Ollama build from GitHub into the HumanTalk cache (no administrator rights needed)."""
    name = _ollama_asset(info)
    if w.dry:
        tui.say("info", tui.dim(t(f"演示模式：将从 GitHub 下载 {name}", f"dry run: would download {name} from GitHub")))
        return "ollama"
    try:
        with tui.Spinner(t("正在查询 Ollama 的最新版本", "Looking up the latest Ollama release")):
            tag, asset = _github_asset("ollama/ollama", lambda n: n == name, latest_only=True)
        if not asset:
            tui.say("fail", t(f"最新版本中未包含 {name}。", f"the latest release has no {name}."))
            return None
        root = ollama_dir() / tag
        root.mkdir(parents=True, exist_ok=True)
        archive = root / name
        _download(asset["browser_download_url"], archive, name)
        with tui.Spinner(t("正在解压", "Unpacking")):
            _unpack(archive, root)
        archive.unlink(missing_ok=True)
    except Exception as e:
        tui.say("fail", t(f"下载 Ollama 失败：{e}", f"could not download Ollama: {e}"))
        return None
    exe = next((p for p in root.rglob("*") if p.name in ("ollama", "ollama.exe") and p.is_file()), None)
    if not exe:
        tui.say("fail", t(f"解压后未找到 ollama（{root}）。", f"ollama is not in the package ({root})."))
        return None
    exe.chmod(exe.stat().st_mode | 0o111)
    tui.say("ok", t(f"已安装 Ollama：{exe}", f"installed Ollama: {exe}"))
    return str(exe)


def install_ollama_app(w, info):
    """Step 3 for Ollama: install the ollama program (Homebrew, winget, the official script, the portable build,
    or a path the user gives). Returns its path, or None."""
    exe = info["ollama"]
    if exe:
        tui.say("ok", t(f"已有 Ollama：{exe}", f"Ollama is installed: {exe}"))
        return exe
    tui.say("info", t("本机尚未安装 Ollama，可由安装向导完成安装。", "Ollama is not installed on this computer; the wizard can install it."))
    portable = _ollama_asset(info)
    opts = []
    if info["os"] == "Darwin" and info["brew"]:
        opts.append(("brew", t("使用 Homebrew 安装", "Install with Homebrew"), "brew install ollama"))
    if info["os"] == "Windows" and info["winget"]:
        opts.append(("winget", t("使用 winget 安装", "Install with winget"), "winget install Ollama.Ollama"))
    if info["os"] == "Linux":
        opts.append(("script", t("官方安装脚本", "Official install script"),
                     t("curl -fsSL https://ollama.com/install.sh | sh · 需要 sudo 权限，并注册为系统服务",
                       "curl -fsSL https://ollama.com/install.sh | sh · needs sudo; sets it up as a system service")))
    if portable:
        opts.append(("portable", t("下载免安装版本", "Download the portable build"),
                     t(f"从 GitHub 下载 {portable} 至 {ollama_dir()}，无需管理员权限",
                       f"{portable} from GitHub into {ollama_dir()}; no administrator rights needed")))
    opts += [("path", t("已安装，手动指定路径", "Already installed: specify the path"),
              t("ollama 可执行文件的位置", "where the ollama executable is")),
             ("skip", t("以上方式均不适用", "None of the above"), t("返回后可重试，或更换运行方式", "return to retry or choose another way to run"))]
    root_user = hasattr(os, "geteuid") and os.geteuid() == 0
    default = opts[0][0]
    if info["os"] == "Linux" and portable and not root_user:
        default = "portable"  # the script needs sudo, which a script or agent run cannot answer
    while True:
        choice = w.ask(t("请选择 Ollama 的安装方式", "Select how to install Ollama"), opts, default)
        if choice == "skip":
            return None
        if choice == "path":
            exe = _ask_exe_path(w, ("ollama", "ollama.exe"), "ollama")
            if exe:
                return exe
            continue
        if choice == "portable":
            exe = fetch_ollama(w, info)
            if exe or w.yes:
                return exe
            continue
        cmd = {"brew": ["brew", "install", "ollama"],
               "winget": ["winget", "install", "--id", "Ollama.Ollama", *WINGET_FLAGS],
               "script": ["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"]}[choice]
        w.run(cmd, t("安装 Ollama", "Install Ollama"))
        if w.dry:
            return "ollama"
        refresh_windows_path()
        exe = find_ollama()
        if exe:
            tui.say("ok", t(f"已找到 Ollama：{exe}", f"found Ollama: {exe}"))
            return exe
        if w.yes:
            return None
        if w.last_run == "ok":
            tui.say("warn", t("安装命令已执行完毕，但未找到 ollama。请选择其他安装方式：",
                              "The install finished, but ollama cannot be found. Please choose another installation method:"))


def _ollama_up() -> bool:
    url = OLLAMA_URL.removesuffix("/v1") + "/api/version"
    try:
        with _no_proxy_for_localhost(url):
            with urllib.request.urlopen(url, timeout=3) as r:
                return r.status == 200
    except Exception:
        return False


def ensure_ollama_up(w, exe) -> bool:
    """Before registering the model: make sure the Ollama server answers, starting `ollama serve` if asked to."""
    if _ollama_up():
        return True
    if w.dry:
        tui.say("info", tui.dim(t("演示模式：如 Ollama 服务未运行，将在后台启动 ollama serve",
                                  "dry run: would start `ollama serve` in the background if it is not running")))
        return True
    log = config.cache_dir() / "ollama-serve.log"
    while True:
        choice = w.ask(t("Ollama 服务未运行，请选择启动方式", "The Ollama server is not running. Select how to start it"), [
            ("start", t("由安装向导在后台启动", "Start it in the background now"),
             t(f"执行 ollama serve，日志：{log}", f"runs ollama serve; log {log}")),
            ("self", t("手动启动", "Start it manually"),
             t("打开 Ollama 应用或运行 ollama serve 后继续", "open the Ollama app or run ollama serve, then continue")),
            ("skip", t("暂时跳过", "Skip for now"), ""),
        ], "start")
        if choice == "skip":
            return False
        if choice == "self":
            if w.confirm(t("Ollama 服务是否已启动？", "Is the Ollama server running now?"), default=True) and _ollama_up():
                return True
            tui.say("warn", t("仍无法连接 Ollama 服务（127.0.0.1:11434）。", "The Ollama server (127.0.0.1:11434) does not answer yet."))
            continue
        log.parent.mkdir(parents=True, exist_ok=True)
        kw = dict(stdin=subprocess.DEVNULL, stdout=open(log, "w"), stderr=subprocess.STDOUT)
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
        else:
            kw["start_new_session"] = True
        try:
            subprocess.Popen([exe, "serve"], **kw)
        except OSError as e:
            tui.say("fail", t(f"无法运行 {exe}：{e}", f"cannot run {exe}: {e}"))
            return False
        with tui.Spinner(t("正在启动 Ollama 服务", "Starting the Ollama server"), detail=lambda: serve.log_tail(log)):
            deadline = time.time() + 90
            while time.time() < deadline and not _ollama_up():
                time.sleep(1)
        if _ollama_up():
            w.ollama_started = True
            tui.say("ok", t("Ollama 服务已启动（127.0.0.1:11434）。", "The Ollama server is running (127.0.0.1:11434)."))
            return True
        tui.say("fail", t(f"Ollama 服务启动失败：{serve.log_error(log)}；日志 {log}",
                          f"The Ollama server did not start: {serve.log_error(log)}; log {log}"))
        if w.yes:
            return False


def ollama_create(w, exe, gguf: Path) -> bool:
    """Before the self-test, for Ollama: make sure its server runs, then register the GGUF as ``humantalk``."""
    if not ensure_ollama_up(w, exe):
        return False
    if w.dry:
        tui.say("info", tui.dim(t(f"演示模式：将用 {gguf} 在 Ollama 中注册 humantalk 模型",
                                  f"dry run: would register {gguf} in Ollama as the model humantalk")))
        return True
    # Ollama ignores the chat template inside the GGUF, so the system prompt goes into the Modelfile.
    modelfile = config.cache_dir() / "Modelfile"
    modelfile.parent.mkdir(parents=True, exist_ok=True)
    modelfile.write_text(f'FROM {gguf}\n\nSYSTEM """{SYSTEM_PROMPT}"""\n\n'
                         "PARAMETER temperature 0\nPARAMETER num_ctx 16384\nPARAMETER num_predict 8192\n",
                         encoding="utf-8")
    size = gguf.stat().st_size if gguf.is_file() else 0
    tui.say("info", t(f"注册时 Ollama 会将模型复制到其自身的存储目录（约 {tui.human_size(size)}）。",
                      f"Ollama copies the model into its own storage while registering it (about {tui.human_size(size)})."))
    return w.run([exe, "create", "humantalk", "-f", str(modelfile)],
                 t("在 Ollama 中注册 humantalk 模型", "Register the model humantalk in Ollama"))


# ---------------------------------------------------------------- 3. install: an existing server
def setup_server(w):
    if w.a.server_url:
        url = w.a.server_url
        tui.answered(t("服务地址", "Server address"), url, "--server-url")
    else:
        url = w.text(t("服务地址", "Server address"), "http://127.0.0.1:8000/v1")
    model = w.a.model or w.text(t("模型名", "Model name"), "humantalk")
    reachable = True
    if not w.dry:
        try:
            base = url.rstrip("/").removesuffix("/v1")
            with tui.Spinner(t(f"正在连接 {url}", f"Connecting to {url}")):
                with urllib.request.urlopen(base + "/v1/models", timeout=10) as r:
                    status = r.status
            tui.say("ok", t(f"服务连接正常（HTTP {status}）", f"the server answers (HTTP {status})"))
        except Exception as e:
            reachable = False
            tui.say("warn", t(f"暂时无法连接 {url}（{e}）；设置仍将保存，服务启动后即可使用。",
                              f"cannot reach {url} yet ({e}); the settings are saved anyway and work once it runs."))
    return url, model, reachable


# ---------------------------------------------------------------- 5. a local service (vLLM / llama-server)
def start_service(w, spec) -> tuple[bool, str]:
    """Before the self-test, for a local service: start it in the background and wait until it answers.
    Returns (True, url) or (False, what went wrong)."""
    engine = spec["engine"]
    label = serve.ENGINE_LABELS[engine]
    running = serve.status()
    if running and running["running"] and w.service and running["pid"] == w.service["pid"]:
        spec["port"] = running["port"]  # started by this wizard a moment ago: keep it
        return True, running["url"]
    if running and running["running"]:
        rlabel = serve.ENGINE_LABELS[running["engine"]]
        tui.say("info", t(f"已有一个 HumanTalk 本地服务正在运行（{rlabel}，{running['url']}）。",
                          f"A HumanTalk local service is already running ({rlabel}, {running['url']})."))
        if w.dry or not w.confirm(t("是否停止该服务，并按本次选择重新启动？", "Stop it and start the one just chosen?"), default=True):
            if not w.dry:
                tui.say("ok", t("将继续使用正在运行的服务。", "Keeping the running service."))
            spec["port"] = running["port"]
            return True, running["url"]
        serve.stop()
    spec["port"] = serve.pick_port(spec["host"], serve.DEFAULT_PORTS[engine])
    url = serve.url_of(spec)
    if w.dry:
        tui.say("info", tui.dim(t(f"演示模式：将在后台启动 {label}，地址 {url}", f"dry run: would start {label} at {url}")))
        return True, url
    try:
        cmd, env = serve.build_command(spec)
    except RuntimeError as e:
        tui.say("fail", str(e))
        return False, t("无法启动", "cannot start")
    print(f"  {tui.bold(t(f'在后台启动 {label}', f'Start {label} in the background'))}"
          f"{tui.dim(t('（关闭终端后仍会继续运行）', ' (keeps running after the terminal closes)'))}")
    print(f"    {tui.dim('$')} {tui.cyan(' '.join(f'{k}={v}' for k, v in env.items()) + (' ' if env else '') + _shell(cmd))}")
    if not w.confirm(t("是否立即启动？", "Start the service now?"), default=True):
        return False, t("未启动", "not started")
    try:
        st = serve.start(spec)
    except RuntimeError as e:
        tui.say("fail", str(e))
        return False, t("无法启动", "cannot start")
    w.service = st
    try:
        with tui.Spinner(t(f"正在启动 {label}（加载模型，通常需要 1–3 分钟）", f"Starting {label} (loading the model, usually 1–3 min)"),
                         detail=lambda: serve.log_tail(Path(st["log"]))) as sp:
            serve.wait_ready(st)
    except RuntimeError as e:
        _stop_started_service(w, quiet=True)
        tui.say("fail", str(e))
        if engine == "vllm" and not serve.is_managed_vllm(spec.get("vllm") or serve.find_vllm()):
            tui.say("info", t("当前使用的是本机已安装的 vLLM，它可能与所在环境中的 transformers 等依赖版本不兼容。"
                              "返回第 2 步重新选择，并在安装时选“安装独立的 vLLM”，通常可以解决。",
                              "This is the vLLM that was already installed; it may not match the transformers version "
                              "next to it. Going back to step 2 and choosing “Install a separate vLLM” usually fixes it."))
        return False, t(f"启动失败，日志：{st['log']}", f"did not start; log {st['log']}")
    except KeyboardInterrupt:
        _stop_started_service(w, quiet=True)
        raise
    tui.say("ok", t(f"本地服务已就绪：{tui.bold(st['url'])}（用时 {tui.duration(sp.elapsed)}，日志 {st['log']}）",
                    f"local service ready: {tui.bold(st['url'])} ({tui.duration(sp.elapsed)}; log {st['log']})"))
    return True, st["url"]


def _stop_started_service(w, quiet=False):
    if w.service:
        serve.stop()
        if not quiet:
            tui.say("info", t("已停止本次启动的本地服务。", "Stopped the local service started a moment ago."))
        w.service = None


# ---------------------------------------------------------------- 5. self-test
def selftest(cfg) -> tuple[str, str]:
    """Polish one sentence with exactly the saved settings. Returns (ok | fail, detail)."""
    from .cli import backend_from_config
    from .core import Polisher
    kind = cfg.get("backend")
    try:
        if kind == "server":  # connects on the first request; nothing to load here
            backend = backend_from_config(cfg, server_url=cfg["server_url"], model=cfg.get("model"))
        else:
            log = config.cache_dir() / "llama-server.log"
            # The model is already on disk, so loading prints nothing worth showing (transformers' shard bars).
            with tui.Spinner(t("正在加载模型", "Loading the model"),
                             detail=(lambda: serve.log_tail(log)) if kind == "llamacpp" else None) as sp, \
                    contextlib.redirect_stderr(io.StringIO()):
                backend = backend_from_config(cfg, backend=kind)
            tui.say("ok", t(f"模型已加载（{tui.duration(sp.elapsed)}）", f"model loaded ({tui.duration(sp.elapsed)})"))
        with Polisher(backend, progress=False) as p, tui.Spinner(t("正在润色测试句", "Polishing a test sentence")):
            out = p.polish(SELFTEST_IN).strip()
    except Exception as e:
        first_line = (str(e).strip().splitlines() or [type(e).__name__])[0]
        tui.say("fail", t(f"自检失败：{e}", f"self-test failed: {e}"))
        return "fail", first_line[:80]
    print(f"    {tui.dim(t('原文', 'Draft '))}  {SELFTEST_IN}")
    print(f"    {tui.dim(t('输出', 'Output'))}  {out}")
    good = (out and out != SELFTEST_IN and "64" in out and "可能" in out
            and 0.5 <= len(out) / len(SELFTEST_IN) <= 2 and not out.startswith(("润色后", "以下是")))
    if good:
        tui.say("ok", t("自检通过。", "Self-test passed."))
        return "ok", t("测试句润色结果正常", "the test sentence was polished correctly")
    tui.say("fail", t("输出不符合预期，请参阅 docs/USAGE.md 的“排错”一节。",
                      "The output looks wrong; see the troubleshooting section of docs/USAGE.md."))
    return "fail", t("输出不符合预期", "the output looks wrong")


# ---------------------------------------------------------------- main
def run(a):
    if not a.yes and not sys.stdin.isatty():
        sys.exit("[humantalk] " + t("错误：当前不是交互式终端；请加 --yes 重新运行，并用 --backend / --quant / --agent 指定选项"
                                    "（见 humantalk install --help）",
                                    "error: not an interactive terminal; rerun with --yes and choose with "
                                    "--backend / --quant / --agent (see humantalk install --help)"))
    w = Wizard(a)
    try:
        code = _wizard(w)
    except (KeyboardInterrupt, EOFError):
        tui.fullscreen(False)
        print()
        kept = (t(f"已保存的设置位于 {w.saved}。", f"The settings saved so far are in {w.saved}. ") if w.saved
                else t("本次未保存任何设置。", "No settings were saved. "))
        if w.service:
            kept += t("本地服务仍在后台运行（可在 humantalk serve 中停止）。",
                      "The local service keeps running (stop it in humantalk serve). ")
        tui.say("warn", t(f"已退出安装向导。{kept}可随时重新运行 humantalk install。",
                          f"Setup stopped. {kept}Run humantalk install again at any time."))
        sys.exit(130)
    finally:
        tui.fullscreen(False)  # never leave the terminal on the alternate screen
    if code:
        sys.exit(code)


def _wizard(w) -> int:
    """The steps as a small state machine.

    A failed step 3, 4 or 5 never moves on: the user can retry it, go back to step 2 and choose another way of
    running the model, or quit. ← on a question returns to the previous question: within a step to the one
    before, and from a step's first question to the last question of the step before it that can be asked
    again: steps 3-5 do work that is not undone, so they lead back to step 2, and step 2 leads to step 0.
    """
    if tui.interactive() and not w.yes:
        tui.fullscreen(True)  # each step on its own screen; the summary goes to the normal screen at the end
    else:
        tui.banner(__version__)
        if w.dry:
            print("  " + tui.yellow("演示模式（--dry-run）：只展示，不执行、不保存 · Dry run: nothing is run or saved"))

    stage, first, failed = "lang", True, {}
    info = backend = quant = engine = ctx = model = cfg = None
    test, attempt, asked_test, came_back = "skip", 0, False, False
    while True:
        try:
            if stage == "lang":
                choose_language(w)
                stage = "scan"

            elif stage == "scan":
                _enter(w, 1, t("扫描设备", "Scan this computer"))
                with tui.Spinner(t("正在扫描本机", "Scanning")):
                    info = scan()
                show_scan(info)
                stage = "choose"

            elif stage == "choose":
                _stop_started_service(w)  # coming back after a local service was started
                w.results.clear()
                _enter(w, 2, t("选择运行方式", "Choose how to run")
                         + ("" if first or came_back else tui.dim(t("（重新选择）", " (again)"))))
                backend, quant, engine = choose(w, info, use_flags=first, failed=failed, resume=came_back)
                w.backend = backend
                first = came_back = False
                w.record(t("运行方式", "Way to run"), "ok", backend_label(backend, engine, quant))
                stage, attempt = "install", 0

            elif stage == "install":  # step 3: the programs this way of running needs
                attempt += 1
                _enter(w, 3, t("安装依赖", "Install what it needs") + _attempt(attempt))
                done, ctx, fix = _install(w, info, backend, quant, engine)
                if done:
                    stage, attempt = "model", 0
                    continue
                action = _after_failure(w, t("依赖安装未完成", "The installation did not finish"),
                                        t("重试安装", "Retry the installation"))
                if action == "retry":
                    with tui.Spinner(t("正在重新扫描本机", "Scanning again")):
                        info = scan()  # the user may have installed something meanwhile
                elif action == "back":
                    failed[failed_key(backend, engine)] = t("上次安装未完成", "failed to install just now")
                    stage = "choose"
                else:
                    return _finish(w, "deps", fix)

            elif stage == "model":  # step 4: the model files; their location goes into the settings
                attempt += 1
                _enter(w, 4, t("下载模型", "Get the model") + _attempt(attempt))
                kind = model_kind(backend, engine)
                if kind is None:
                    tui.say("info", t("已有服务自带模型，跳过此步骤。", "The server has its own model; skipped."))
                    done, model = True, None
                else:
                    done, model, fix = model_step(w, kind, quant)
                if not done:
                    action = _after_failure(w, t("模型尚未就绪", "The model is not ready"),
                                            t("重试（可更换下载源或位置）", "Retry (another source or place is fine)"))
                    if action == "back":
                        failed[failed_key(backend, engine)] = t("上次模型未就绪", "the model was not ready just now")
                        stage = "choose"
                    elif action == "exit":
                        return _finish(w, "model", fix)
                    continue
                if model and model.get("quant") and model["quant"] != quant:
                    tui.say("info", t(f"指定的模型文件为 {model['quant']}，将按 {model['quant']} 使用。",
                                      f"The model file given is {model['quant']}; using it as {model['quant']}."))
                    quant = model["quant"]
                    w.record(t("运行方式", "Way to run"), "ok", backend_label(backend, engine, quant))
                cfg = settings_for(backend, quant, engine, ctx, model, w.lang)
                if backend != "service" and not w.dry:  # a service is saved once it has started (its port is known then)
                    _save(w, cfg)
                stage, attempt = "run", 0

            elif stage == "run":  # step 5: start what needs starting, then the self-test
                attempt += 1
                title = t("启动并自检", "Start and self-test") if backend in ("service", "ollama") else t("自检", "Self-test")
                _enter(w, 5, title + _attempt(attempt))
                test = _step5(w, cfg, backend, quant, ctx, model)
                asked_test = not (w.dry or w.a.no_test or w.yes)
                if test != "fail":
                    stage = "skill"
                    continue
                action = _after_failure(w, t("本步骤未能完成", "This step did not work"), t("重试", "Retry"))
                if action == "back":
                    failed[failed_key(backend, engine)] = t("上次未能正常运行", "did not run just now")
                    stage = "choose"
                elif action == "exit":
                    return _finish(w, "test", "")

            elif stage == "skill":  # step 6
                _enter(w, 6, t("接入 Claude Code / Codex", "Add to Claude Code / Codex"))
                _step_skill(w, info)
                return _finish(w, "ok", "", test)

        except tui.Back:
            if not tui.is_fullscreen():  # in full screen the step is simply drawn again
                print(tui.dim("  " + t("↩ 返回上一题", "↩ back to the previous question")))
            stage, attempt = {"choose": "lang", "install": "choose", "model": "choose", "run": "choose",
                              "skill": "run" if asked_test else "choose"}.get(stage, stage), 0
            came_back = stage == "choose"  # step 2 then re-asks only its last question


def _crumbs():
    return [t("语言", "Language"), t("扫描", "Scan"), t("运行方式", "How to run"), t("依赖", "Install"),
            t("模型", "Model"), t("自检", "Self-test"), t("智能体", "Agents")]


def _enter(w, n, title):
    """Start step n: in full screen, a fresh screen with the logo and the progress through the steps on top."""
    note = tui.yellow(t("演示模式（--dry-run）：只展示，不执行、不保存", "Dry run: nothing is run or saved")) if w.dry else ""
    tui.screen(n, STEPS, title, _crumbs() if n else None, __version__, note)


def _attempt(n):
    return tui.dim(t(f"（第 {n} 次）", f" (attempt {n})")) if n > 1 else ""


def _save(w, cfg):
    w.saved = config.save(cfg)
    tui.say("ok", t(f"设置已保存到 {w.saved}", f"settings saved to {w.saved}"))
    w.record(t("设置", "Settings"), "ok", str(w.saved))


def _install(w, info, backend, quant, engine=None) -> tuple[bool, dict, str]:
    """Step 3: the programs each way of running needs. Returns (done, what was found, what to do if not done)."""
    ctx: dict = {}
    if backend == "transformers":
        done = install_transformers(w, info)
        w.record(t("依赖", "Packages"), "ok" if done else "fail",
                 "torch / transformers" + ("" if done else t(" 安装未完成", " not installed")))
        return done, ctx, t("手动运行 ", "run ") + f"{sys.executable} -m pip install " + " ".join(f"'{d}'" for d in TRANSFORMERS_DEPS)
    if backend == "llamacpp" or (backend == "service" and engine == "llamacpp"):
        exe = install_llamacpp(w, info)
        if exe and exe != "llama-server":
            ctx["llama_server"] = exe  # an absolute path: works even where PATH has not caught up (Windows)
        w.record("llama-server", "ok" if exe else "fail",
                 t("演示模式，未安装", "dry run, not installed") if w.dry and not info["llama_server"]
                 else exe or t("未找到", "not found"))
        return bool(exe), ctx, t("安装 llama.cpp 后重试（或通过 --llama-server 指定路径）",
                                 "install llama.cpp, then retry (or give its path with --llama-server)")
    if backend == "service":
        exe = install_vllm(w)
        if exe and exe != "vllm":
            ctx["vllm"] = exe
        w.record("vLLM", "ok" if exe else "fail",
                 t("演示模式，未安装", "dry run, not installed") if w.dry and exe == "vllm" else exe or t("安装未完成", "not installed"))
        return bool(exe), ctx, t("安装 vLLM 后重试，或改用 llama-server 引擎", "install vLLM and retry, or use the llama-server engine")
    if backend == "ollama":
        exe = install_ollama_app(w, info)
        ctx["ollama"] = exe
        w.record("Ollama", "ok" if exe else "fail", exe or t("安装未完成", "not installed"))
        return bool(exe), ctx, t("安装 Ollama（https://ollama.com/download）后重试", "install Ollama (https://ollama.com/download), then retry")
    url, model, reachable = setup_server(w)
    ctx.update(server_url=url, model=model)
    w.record(t("服务", "Server"), "ok" if reachable else "warn", url + ("" if reachable else t("（暂时无法连接）", " (not reachable yet)")))
    return True, ctx, ""


def model_kind(backend, engine):
    if backend == "server":
        return None
    return "bf16" if backend == "transformers" or engine == "vllm" else "gguf"


def settings_for(backend, quant, engine, ctx, model, lang="zh") -> dict:
    """What `humantalk polish` needs to run without asking anything: including where the model files are."""
    where = {"repo": model["repo"], **({"gguf": model["gguf"]} if model and model.get("gguf") else {})} if model else {}
    if backend == "transformers":
        cfg = {"backend": "transformers", **where}
    elif backend == "llamacpp":
        cfg = {"backend": "llamacpp", "quant": quant, **where,
               **({"llama_server": ctx["llama_server"]} if ctx.get("llama_server") else {})}
    elif backend == "service":
        spec = {"engine": engine, "host": "127.0.0.1", **where,
                **({"quant": quant} if engine == "llamacpp" else {}),
                **{k: ctx[k] for k in ("vllm", "llama_server") if ctx.get(k)}}
        cfg = {"backend": "server", "model": "humantalk", "serve": spec}
    elif backend == "ollama":
        cfg = {"backend": "server", "server_url": OLLAMA_URL, "model": "humantalk",
               **({"ollama": ctx["ollama"]} if ctx.get("ollama") and ctx["ollama"] != "ollama" else {})}
    else:
        cfg = {"backend": "server", "server_url": ctx["server_url"], "model": ctx["model"]}
    return {"lang": lang, **cfg}


# ---------------------------------------------------------------- 4. the model files
def model_step(w, kind, quant) -> tuple[bool, dict | None, str]:
    """Download the model files, or take a local copy. Returns (done, {"repo": dir[, "gguf": file]}, fix)."""
    a = w.a
    what = (t("safetensors 权重（约 23.4 GB，供 transformers / vLLM 使用）", "safetensors weights (about 23.4 GB, for transformers / vLLM)")
            if kind == "bf16" else f"{download.gguf_name(quant)}（{QUANTS[quant][0]} GB）")
    print(f"  {t('需要的模型文件：', 'Model files needed: ')}{tui.bold(what)}")

    given = a.model_path or (a.repo if a.repo and Path(a.repo).expanduser().exists() else None)
    if given:
        model, why = download.check_local(given, kind, quant)
        if model:
            tui.answered(t("模型位置", "Model location"), model.get("gguf") or model["repo"], "--model-path")
            w.record(t("模型", "Model"), "ok", model.get("gguf") or model["repo"])
            return True, model, ""
        tui.say("fail", why)
        w.record(t("模型", "Model"), "fail", t("--model-path 指定的位置不可用", "the --model-path location is not usable"))
        return False, None, t("请检查 --model-path 指定的路径", "check the path given with --model-path")

    saved = config.load().get("repo")
    candidates = [a.model_dir, saved if saved and Path(saved).expanduser().is_dir() else None, download.default_dir()]
    for c in dict.fromkeys(str(Path(c).expanduser()) for c in candidates if c):
        model = download.check_local(c, kind, quant)[0]
        if model:
            where = model.get("gguf") or model["repo"]
            tui.say("ok", t(f"模型已位于 {where}，无需重复下载。", f"the model is already in {where}; nothing to download."))
            w.record(t("模型", "Model"), "ok", where)
            return True, model, ""

    st = {}

    def q_source():
        st["source"], st["endpoint"] = _choose_source(w)
        if st["source"] == "local":
            return not a.source
        host = st["endpoint"].split("://", 1)[-1]
        with tui.Spinner(t(f"正在从 {host} 获取文件列表", f"Getting the file list from {host}")):
            try:
                st["files"] = download.wanted(download.list_files(st["endpoint"]), kind, quant)
            except Exception as e:
                st["error"] = e
        return not a.source

    def q_dest():
        if st["source"] == "local" or "error" in st:
            return False
        st["dest"] = _choose_dest(w, sum(st["files"].values()))
        return not (a.model_dir or w.yes)

    def q_confirm():
        st["go"] = True
        if st["source"] == "local" or "error" in st or w.dry:
            return False
        files, dest = st["files"], st["dest"]
        total, left = sum(files.values()), download.missing_bytes(files, dest)
        if left == 0:
            return False
        host = st["endpoint"].split("://", 1)[-1]
        roomy = download.free_gb(dest) * 1e9 > left + 1e9
        summary = (t(f"{len(files)} 个文件，共 {tui.human_size(total)}", f"{len(files)} files, {tui.human_size(total)}")
                   + (t(f"，已有 {tui.human_size(total - left)}，还需下载 {tui.human_size(left)}",
                        f"; {tui.human_size(total - left)} already here, {tui.human_size(left)} to go") if left < total else ""))
        question = (t(f"是否从 {host} 下载 {summary}？", f"Download {summary} from {host}?") if roomy
                    else t("磁盘空间不足，是否仍要下载？", "Not enough disk space. Download anyway?"))
        st["go"] = w.confirm(question, default=roomy)  # never start a download that cannot fit on a bare Enter
        return True

    _questions([q_source, q_dest, q_confirm])
    if st["source"] == "local":
        return _ask_local(w, kind, quant)
    host = st["endpoint"].split("://", 1)[-1]
    if "error" in st:
        tui.say("fail", t(f"无法从 {host} 获取文件列表：{st['error']}", f"cannot get the file list from {host}: {st['error']}"))
        w.record(t("模型", "Model"), "fail", t(f"无法连接 {host}", f"cannot reach {host}"))
        return False, None, t("请更换下载源后重试，或手动下载后选择“使用已下载的模型”",
                              "retry with another source, or download by hand and choose “Already downloaded”")
    files, dest, endpoint = st["files"], st["dest"], st["endpoint"]
    total = sum(files.values())
    left = download.missing_bytes(files, dest)
    summary = (t(f"{len(files)} 个文件，共 {tui.human_size(total)}", f"{len(files)} files, {tui.human_size(total)}")
               + (t(f"，已有 {tui.human_size(total - left)}，还需下载 {tui.human_size(left)}",
                    f"; {tui.human_size(total - left)} already here, {tui.human_size(left)} to go") if left < total else ""))
    if w.dry:
        tui.say("info", tui.dim(t(f"演示模式：将从 {host} 下载 {summary} 到 {dest}",
                                  f"dry run: would download {summary} from {host} into {dest}")))
        w.record(t("模型", "Model"), "ok", t(f"演示模式：将下载到 {dest}", f"dry run: would go into {dest}"))
        return True, {"repo": str(dest)}, ""
    if left == 0:
        tui.say("ok", t(f"{dest} 中的模型文件已完整。", f"the model files in {dest} are complete."))
    else:
        if not st["go"]:
            w.record(t("模型", "Model"), "skip", t("未下载", "not downloaded"))
            return False, None, t("运行需要模型文件：请重试并下载，或选择“使用已下载的模型”",
                                  "the model files are needed: retry and download, or choose “Already downloaded”")
        bar = tui.Progress(t("模型文件", "model files"))

        def progress(done, tot, name, i, n):
            bar.label = f"{i}/{n} {name}"
            bar.update(done, tot)

        def retry(i, n, err):
            tui.clear_line()
            tui.say("warn", t(f"网络连接中断（{err}），正在从断点自动重试（{i}/{n}）……",
                              f"connection dropped ({err}); retrying {i}/{n} from where it stopped…"))
        try:
            download.fetch(endpoint, files, dest, on_progress=progress, on_retry=retry)
        except KeyboardInterrupt:
            print()
            tui.say("info", t("下载已暂停。已下载的部分将予以保留，再次运行 humantalk install 时将从断点继续。",
                              "Download paused; what is downloaded is kept and humantalk install continues from there."))
            raise
        except Exception as e:
            print()
            tui.say("fail", t(f"下载失败：{e}", f"download failed: {e}"))
            tui.say("info", t("已下载的部分将予以保留，重试时将从断点继续；也可更换下载源。",
                              "What is downloaded is kept and a retry continues from there; another source is fine too."))
            w.record(t("模型", "Model"), "fail", t(f"下载失败（{host}）", f"download failed ({host})"))
            return False, None, t("重新运行 humantalk install 以继续下载，或更换下载源",
                                  "run humantalk install again to continue, or use another source")
        bar.label = t(f"{len(files)} 个模型文件", f"{len(files)} model files")
        bar.finish()
    model, why = download.check_local(dest, kind, quant)
    if not model:
        tui.say("fail", t(f"下载已完成，但模型文件不完整：{why}", f"downloaded, but the model is incomplete: {why}"))
        w.record(t("模型", "Model"), "fail", t("文件不完整", "incomplete files"))
        return False, None, t("重试下载", "retry the download")
    w.record(t("模型", "Model"), "ok", model.get("gguf") or model["repo"])
    return True, model, ""


def _choose_source(w) -> tuple[str, str | None]:
    """hf / mirror / env (a custom HF_ENDPOINT) / local, and the endpoint to download from."""
    a = w.a
    env = os.environ.get("HF_ENDPOINT", "").rstrip("/")
    endpoints = dict(download.ENDPOINTS)
    if env and env not in endpoints.values():
        endpoints["env"] = env
    names = {"hf": t("Hugging Face 主站", "Hugging Face"), "mirror": t("HF Mirror 镜像", "HF Mirror"),
             "local": t("使用已下载的模型", "Already downloaded")}
    if a.source:
        tui.answered(t("下载源", "Source"), names[a.source], "--source")
        return a.source, endpoints.get(a.source)
    if "hf" not in w.latency:
        with tui.Spinner(t("正在测试各下载源的连接速度", "Testing the connection to each source")):
            w.latency["hf"] = download.probe(endpoints)
    latency = w.latency["hf"]

    def note(k):
        return "" if latency[k] is None else t(f" · 响应 {latency[k] * 1000:.0f} ms", f" · {latency[k] * 1000:.0f} ms")

    def unreachable(k):
        return t("无法连接", "unreachable") if latency[k] is None else ""
    opts = [("hf", names["hf"], "huggingface.co" + note("hf"), unreachable("hf")),
            ("mirror", names["mirror"], "hf-mirror.com" + t(" · 中国大陆网络通常更快", " · usually faster from mainland China")
             + note("mirror"), unreachable("mirror"))]
    if "env" in endpoints:
        opts.append(("env", "HF_ENDPOINT", env + note("env"), unreachable("env")))
    opts.append(("local", names["local"], t("指定本地目录或 .gguf 文件", "give a local directory or .gguf file")))
    reachable = sorted((v, k) for k, v in latency.items() if v is not None)
    preferred = next((k for k, base in endpoints.items() if env and base == env), None)
    default = preferred if preferred and latency.get(preferred) is not None else (reachable[0][1] if reachable else "local")
    source = w.ask(t("请选择模型来源", "Select the model source"), opts, default)
    return source, endpoints.get(source)


def _choose_dest(w, total_bytes: int) -> Path:
    """Where to put the downloaded files (the place is written into the settings)."""
    need = total_bytes / 1e9
    if w.a.model_dir:
        dest = Path(w.a.model_dir).expanduser().resolve()
        tui.answered(t("下载位置", "Download into"), str(dest), "--model-dir")
    else:
        default = download.default_dir()
        free = download.free_gb(default)
        enough = free > need + 1
        if w.yes:
            dest = default
            tui.answered(t("下载位置", "Download into"), str(dest), t("--yes：默认位置", "--yes: default place"))
        else:
            choice = w.ask(t("请选择下载位置", "Select the download location"), [
                ("default", str(default), t(f"可用空间 {free:.0f} GB", f"{free:.0f} GB free"),
                 "" if enough else t(f"空间不足，需要 {need:.1f} GB", f"not enough space: {need:.1f} GB needed")),
                ("other", t("选择其他目录", "Another directory"),
                 t("如容量更大的数据盘；该位置将写入设置，推理时直接从此处加载",
                   "e.g. a bigger data disk; the place is saved and the model is loaded from there")),
            ], "default" if enough else "other")
            dest = default
            if choice == "other":
                while True:
                    raw = w.text(t("目录路径（不存在时将自动创建）", "Directory (created if missing)"), str(default))
                    dest = Path(raw.strip().strip('"').strip("'")).expanduser().resolve()
                    try:
                        dest.mkdir(parents=True, exist_ok=True)
                    except OSError as e:
                        tui.say("warn", t(f"无法使用 {dest}：{e}", f"cannot use {dest}: {e}"))
                        continue
                    break
    free = download.free_gb(dest)
    if free < need:
        tui.say("warn", t(f"{dest} 所在磁盘仅剩 {free:.0f} GB，模型需要 {need:.1f} GB，下载可能失败。",
                          f"only {free:.0f} GB is free for {dest} and the model needs {need:.1f} GB; the download may fail."))
    return dest


def _ask_local(w, kind, quant) -> tuple[bool, dict | None, str]:
    hint = (t("包含 safetensors 权重的目录", "a directory with the safetensors weights") if kind == "bf16"
            else t(".gguf 文件，或包含它的目录", "a .gguf file, or the directory holding it"))
    for _ in range(3):
        raw = w.text(t(f"模型位置（{hint}）", f"Model location ({hint})"))
        if not raw:
            break
        model, why = download.check_local(raw.replace("\\ ", " ") if os.name != "nt" else raw, kind, quant)
        if model:
            tui.say("ok", t(f"使用 {model.get('gguf') or model['repo']}", f"using {model.get('gguf') or model['repo']}"))
            w.record(t("模型", "Model"), "ok", model.get("gguf") or model["repo"])
            return True, model, ""
        tui.say("warn", t(f"{why}。请重新输入（直接按回车键放弃）。", f"{why}. Try again (Enter alone gives up)."))
    w.record(t("模型", "Model"), "fail", t("未找到可用的本地模型", "no usable local model found"))
    return False, None, t("请确认模型文件位置后重试，或改为在线下载", "check where the model files are and retry, or download them")


# ---------------------------------------------------------------- 5. start + self-test
def _step5(w, cfg, backend, quant, ctx, model) -> str:
    """Start the local service / the Ollama server and model if needed, then the self-test. ok | fail | skip."""
    if backend == "service":
        ok, res = start_service(w, cfg["serve"])
        label = serve.ENGINE_LABELS[cfg["serve"]["engine"]]
        if not ok:
            w.record(t("服务", "Service"), "fail", res)
            return "fail"
        cfg["server_url"] = res
        w.record(t("服务", "Service"), "ok", f"{label} · {res}")
        if not w.dry:
            _save(w, cfg)
    elif backend == "ollama":
        gguf = Path(model.get("gguf") or Path(model["repo"]) / download.gguf_name(quant))
        if not ollama_create(w, ctx["ollama"], gguf):
            w.record(t("Ollama 模型", "Ollama model"), "fail", t("注册失败", "not registered"))
            return "fail"
        w.record(t("Ollama 模型", "Ollama model"), "ok", "humantalk")
    if w.dry:
        tui.say("info", tui.dim(t("演示模式，跳过自检。", "dry run: self-test skipped.")))
        return "skip"
    if w.a.no_test:
        tui.say("info", t("已按 --no-test 跳过自检。", "self-test skipped (--no-test)."))
        w.record(t("自检", "Self-test"), "skip", t("未运行（--no-test）", "not run (--no-test)"))
        return "skip"
    if not w.confirm(t("是否润色一句测试文本以完成自检？", "Polish a test sentence to verify the setup?"), default=True):
        w.record(t("自检", "Self-test"), "skip", t("未运行", "not run"))
        return "skip"
    test, detail = selftest(cfg)
    tui.dirty()  # model loading may print from C code
    w.record(t("自检", "Self-test"), test, detail)
    return test


def _after_failure(w, what: str, retry_label: str) -> str:
    """retry | back | exit. With --yes there is nobody to ask: stop."""
    if w.yes:
        return "exit"
    print()
    try:
        return w.ask(t(f"{what}，请选择后续操作", f"{what}. Select the next step"), [
        ("retry", retry_label, t("请先按上方提示处理，然后重试", "resolve the issue described above, then retry")),
        ("back", t("更换运行方式", "Choose another way to run"), t("返回第 2 步重新选择", "return to step 2")),
        ("exit", t("退出", "Quit"), t("稍后可重新运行 humantalk install", "run humantalk install again later")),
        ], "retry")
    except tui.Back:
        return "back"


def _step_skill(w, info):
    skill = w.a.agent
    names = {"claude": "Claude Code", "codex": "Codex"}
    sep = t("、", ", ")
    if skill:
        tui.answered("Skill", {"auto": t("安装到本机已有的智能体", "every agent found here"), "claude": "Claude Code",
                               "codex": "Codex", "all": t("Claude Code 和 Codex", "Claude Code and Codex"),
                               "none": t("不安装", "none")}[skill], "--agent")
    elif info["agents"]:
        found = sep.join(names[k] for k in info["agents"])
        print(tui.dim(t("  安装为 Skill 后，在对话中提出润色请求（如“帮我润色这段”）即可调用；智能体会在交付前对照原文核对。",
                        "  Once installed as a Skill, it is used whenever a chat asks to polish Chinese text; the agent checks the result "
                        "against the draft before handing it over.")))
        skill = w.ask(t(f"是否将 HumanTalk 安装为 {found} 的 Skill？", f"Install HumanTalk as a Skill for {found}?"), [
            ("auto", t("安装", "Install"), t(f"安装到本机的 {found}", f"into {found} on this computer")),
            ("none", t("暂不安装", "Do not install"), t("可稍后运行 humantalk install --skill 安装", "humantalk install --skill can install it later")),
        ], "auto")
    else:
        tui.say("info", t("未检测到 Claude Code（~/.claude）或 Codex（~/.codex），已跳过。如需安装，可稍后运行 humantalk install --skill。",
                          "Neither Claude Code (~/.claude) nor Codex (~/.codex) is here; skipped. "
                          "humantalk install --skill does it later."))
        skill = "none"
    if skill == "none":
        w.record("Skill", "skip", t("未安装", "not installed"))
        return
    targets = info["agents"] if skill == "auto" else (["claude", "codex"] if skill == "all" else [skill])
    if not targets:
        tui.say("info", t("未检测到可安装的目标，已跳过。", "nothing to install into; skipped."))
        w.record("Skill", "skip", t("无可安装的目标", "nothing to install into"))
        return
    where = sep.join(names[k] for k in targets)
    if w.dry:
        tui.say("info", tui.dim(t(f"演示模式：将安装到 {where}", f"dry run: would install into {where}")))
        w.record("Skill", "ok", t(f"将安装到 {where}", f"would go into {where}"))
        return
    from .cli import install_skill
    try:
        for d in install_skill(targets):
            tui.say("ok", t(f"已安装 {d}", f"installed {d}"))
    except (OSError, RuntimeError) as e:
        tui.say("fail", t(f"Skill 安装失败：{e}", f"could not install the Skill: {e}"))
        w.record("Skill", "fail", str(e)[:80])
        return
    tui.say("info", t("重启 Claude Code / Codex 后生效。", "Restart Claude Code / Codex to use it."))
    w.record("Skill", "ok", t(f"已安装到 {where}，重启后生效", f"installed into {where}; restart to use it"))


def _finish(w, stage: str, fix: str, test: str = "skip") -> int:
    """stage: deps | model | test (where it stopped after a failure) | ok."""
    why = {"deps": t("依赖安装未完成", "installation incomplete"), "model": t("模型尚未就绪", "model not ready"),
           "test": t("未能正常运行", "did not run")}.get(stage)
    not_reached = t(f"未进行：{why}", f"not reached: {why}")
    if stage == "deps":
        w.record(t("模型", "Model"), "skip", not_reached)
    if stage in ("deps", "model"):
        w.record(t("自检", "Self-test"), "skip", not_reached)
    if why:
        w.record("Skill", "skip", not_reached)
    if tui.is_fullscreen():
        tui.fullscreen(False)
        tui.banner(__version__)
    print()
    sym = {"ok": tui.green(tui.SYM["ok"]), "warn": tui.yellow(tui.SYM["warn"]),
           "fail": tui.red(tui.SYM["fail"]), "skip": tui.dim(tui.SYM["dot"])}
    col = max(tui.width(item) for item in w.results) + 3
    tui.panel(t("安装结果", "Summary"),
              [f"{sym[status]} {tui.pad(item, col)}{detail if status != 'skip' else tui.dim(detail)}"
               for item, (status, detail) in w.results.items()])
    print()
    if w.dry:
        tui.say("info", t("以上为演示：未执行任何命令，也未保存设置。去掉 --dry-run 即可正式安装。",
                          "This was a dry run: nothing was run or saved. Leave out --dry-run to install."), indent="")
        return 0
    if stage in ("deps", "model"):
        print(tui.red(tui.bold(t("安装未完成。", "Setup is not complete. "))) + (t(f"下一步：{fix}。", f"Next: {fix}.") if fix else ""))
        kept = t(f"设置保持为此前保存的版本（{w.saved}）", f"the settings are still those saved before ({w.saved})") if w.saved \
            else t("未保存设置", "no settings were saved")
        print(tui.dim("  " + t(f"{kept}。排错方法请参阅 docs/USAGE.md 的“排错”一节。", f"{kept[0].upper() + kept[1:]}. "
                                                                         "See the troubleshooting section of docs/USAGE.md.")))
        return 1
    if stage == "test":
        head = (t("设置已保存，但自检未通过", "The settings are saved but the self-test failed") if w.saved
                else t("未能正常运行", "It did not run"))
        print(tui.yellow(tui.bold(head + t("，因此未继续安装 Skill。", ", so the Skill was not installed."))))
        if w.service:
            print(tui.dim("  " + t(f"本次启动的本地服务仍在后台运行（{w.service['url']}），可在 humantalk serve 中停止。",
                                   f"The local service started a moment ago keeps running ({w.service['url']}); "
                                   "stop it in humantalk serve.")))
        print(tui.dim("  " + t("排错方法请参阅 docs/USAGE.md 的“排错”一节；处理后请重新运行 humantalk install 进行检查。",
                               "See the troubleshooting section of docs/USAGE.md, then run humantalk install again.")))
        return 1
    tui.say("ok", tui.green(tui.bold(t("安装完成。", "Setup complete.") if test == "ok"
                                    else t("安装完成（未运行自检）。", "Setup complete (no self-test)."))), indent="")
    print()
    cmds = [("humantalk polish", t("浏览器界面", "Browser page")),
            ("humantalk polish draft.md -o polished.md", t("润色文件", "Polish a file"))]
    if w.service or w.backend == "service":
        cmds += [("humantalk serve", t("管理本地服务", "Manage the local service")),
                 ("humantalk serve --start", t("启动服务", "Start the service")),
                 ("humantalk serve --stop", t("停止服务", "Stop the service")),
                 ("humantalk serve --restart", t("重启服务", "Restart the service"))]
    cmds.append(("humantalk install", t("更改配置", "Change settings")))
    col = max(len(c) for c, _ in cmds) + 3
    tui.panel(t("常用命令", "Commands"), [tui.cyan(c.ljust(col)) + tui.dim(what) for c, what in cmds])
    if w.ollama_started:
        print(tui.dim("  " + t("由安装向导启动的 ollama serve 将继续在后台运行；重启计算机后，请打开 Ollama 应用或运行 ollama serve。",
                               "The ollama serve started by the wizard keeps running; after a reboot open the Ollama app "
                               "or run ollama serve.")))
    return 0
