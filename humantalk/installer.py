"""``humantalk install``: a setup wizard.

1. scan the machine (OS, memory, NVIDIA GPUs, disk, tools already installed)
2. recommend a way to run the model and let the user choose
3. install what that way needs (every command is shown and confirmed first)
4. optionally run a self-test, which also downloads the model
5. optionally install the Skill for Claude Code / Codex

Standard library only, so it works right after ``pip install -e .``.
Non-interactive use (agents, scripts): ``humantalk install --yes --backend llamacpp --quant Q8_0 --skill none``.
"""
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from . import config
from .backends import REPO, find_llama_server
from .prompt import SYSTEM_PROMPT

QUANTS = {  # file size GB, recommended minimum memory GB
    "Q4_K_M": (7.4, 16), "Q6_K": (9.8, 16), "Q8_0": (12.7, 24), "bf16": (23.8, 32),
}
TRANSFORMERS_MIN_FREE_GB = 28
TRANSFORMERS_DEPS = ["torch>=2.6", "transformers>=5.23,<6", "accelerate>=1.10"]
OLLAMA_URL = "http://127.0.0.1:11434/v1"
SELFTEST_IN = "本研究对64个样本进行了分析，结果。准确率提升明显，可能与数据分布的变化有关。"

# ---------------------------------------------------------------- terminal helpers
_TTY = sys.stdout.isatty()


def _c(code, s):
    return f"\033[{code}m{s}\033[0m" if _TTY else s


def bold(s): return _c("1", s)
def dim(s): return _c("2", s)
def ok(s): return _c("32", s)
def warn(s): return _c("33", s)
def err(s): return _c("31", s)


def step(n, title):
    print(f"\n{bold(f'[{n}/5] {title}')}")


class Wizard:
    def __init__(self, a):
        self.a = a
        self.yes = a.yes
        self.dry = a.dry_run

    def ask(self, question, options, default):
        """options: list of (key, label). Returns the chosen key."""
        if self.yes:
            return default
        print(question)
        for i, (key, label) in enumerate(options, 1):
            mark = bold(" ←推荐") if key == default else ""
            print(f"  {i}) {label}{mark}")
        d = next(i for i, (k, _) in enumerate(options, 1) if k == default)
        while True:
            ans = input(f"选择 [1-{len(options)}，回车默认 {d}]：").strip()
            if not ans:
                return default
            if ans.isdigit() and 1 <= int(ans) <= len(options):
                return options[int(ans) - 1][0]
            print("请输入选项编号。")

    def confirm(self, question, default=True):
        if self.yes:
            return default
        hint = "Y/n" if default else "y/N"
        ans = input(f"{question} [{hint}]：").strip().lower()
        return default if not ans else ans in ("y", "yes", "是", "好")

    def text(self, question, default):
        if self.yes:
            return default
        ans = input(f"{question} [回车默认 {default}]：").strip()
        return ans or default

    def run(self, cmd, why):
        """Show a command, confirm it, run it. Returns True on success."""
        print(f"  {why}：{bold(' '.join(cmd))}")
        if self.dry:
            print(dim("  （--dry-run：不执行）"))
            return True
        if not self.confirm("  现在执行吗？"):
            print(warn("  已跳过，可以稍后手动执行上面的命令。"))
            return False
        r = subprocess.run(cmd)
        if r.returncode != 0:
            print(err(f"  命令失败（退出码 {r.returncode}）。"))
            return False
        return True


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
    return [(n, t, f) for _, n, t, f in gpus]


def _pkg(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _disk_free_gb():
    p = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface")
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1e9


def _agent_homes():
    from .cli import _agent_homes as homes
    return homes()


def scan():
    info = {
        "os": platform.system(), "arch": platform.machine().lower(), "python": platform.python_version(),
        "ram_gb": _ram_gb(), "gpus": _nvidia_gpus(), "disk_gb": _disk_free_gb(),
        "torch": _pkg("torch"), "transformers": _pkg("transformers"),
        "llama_server": find_llama_server(), "brew": shutil.which("brew"), "winget": shutil.which("winget"),
        "ollama": shutil.which("ollama"),
        "agents": [t for t, h in _agent_homes().items() if h.is_dir()],
    }
    info["apple_silicon"] = info["os"] == "Darwin" and info["arch"] in ("arm64", "aarch64")
    info["gpu_free_gb"] = sum(g[2] for g in info["gpus"])
    return info


def show_scan(info):
    yes, no = ok("✓"), dim("✗")
    chip = "Apple Silicon，统一内存" if info["apple_silicon"] else info["arch"]
    print(f"  系统      {info['os']} {chip} · Python {info['python']}")
    print(f"  内存      {info['ram_gb']:.0f} GB")
    if info["gpus"]:
        names = {}
        for n, _, _ in info["gpus"]:
            names[n] = names.get(n, 0) + 1
        desc = "、".join(f"{c} × {n}" for n, c in names.items())
        print(f"  显卡      {desc}，空闲显存合计 {info['gpu_free_gb']:.0f} GB")
    else:
        print(f"  显卡      未检测到 NVIDIA 显卡")
    print(f"  磁盘      模型缓存所在磁盘剩余 {info['disk_gb']:.0f} GB")
    tf = info["transformers"]
    print(f"  已安装    transformers {yes + ' ' + tf if tf else no}   llama-server {yes if info['llama_server'] else no}"
          f"   Ollama {yes if info['ollama'] else no}")
    agents = info["agents"]
    print(f"  智能体    Claude Code {yes if 'claude' in agents else no}   Codex {yes if 'codex' in agents else no}")


# ---------------------------------------------------------------- 2. choose
def recommend(info):
    if info["gpu_free_gb"] >= TRANSFORMERS_MIN_FREE_GB:
        return "transformers", None
    return "llamacpp", ("Q8_0" if info["ram_gb"] >= 24 else "Q4_K_M")


def choose(w, info):
    rec, rec_quant = recommend(info)
    a = w.a
    backend = a.backend
    if not backend:
        gpu_note = (f"空闲显存 {info['gpu_free_gb']:.0f} GB" if info["gpus"] else "未检测到 NVIDIA 显卡")
        backend = w.ask("选择运行方式：", [
            ("transformers", f"transformers · bf16    NVIDIA 显卡，空闲显存 ≥ {TRANSFORMERS_MIN_FREE_GB} GB，质量最好（本机：{gpu_note}）"),
            ("llamacpp", "llama.cpp · GGUF       Mac / CPU / 小显存，16 GB 内存起步"),
            ("ollama", "Ollama · GGUF          已经在用 Ollama"),
            ("server", "已有服务              连接已经部署好的 vLLM / llama-server 等 OpenAI 兼容服务"),
        ], rec)
    quant = a.quant
    if backend in ("llamacpp", "ollama") and not quant:
        default = rec_quant or ("Q8_0" if info["ram_gb"] >= 24 else "Q4_K_M")
        opts = []
        for q, (size, need) in QUANTS.items():
            note = "" if info["ram_gb"] >= need else warn(f"  本机内存不足 {need} GB")
            opts.append((q, f"{q:<7} 文件 {size:>4} GB，建议内存 ≥ {need} GB{note}"))
        quant = w.ask("选择模型文件（越大越接近 bf16，Q8_0 与 bf16 输出几乎一致）：", opts, default)
    if quant and quant not in QUANTS:
        sys.exit(f"[humantalk] error: unknown --quant {quant}; choose from {', '.join(QUANTS)}")
    if backend == "transformers" and info["gpu_free_gb"] < TRANSFORMERS_MIN_FREE_GB:
        print(warn(f"  注意：本机空闲显存不足 {TRANSFORMERS_MIN_FREE_GB} GB，transformers 可能无法运行。"))
    if quant and info["ram_gb"] and info["ram_gb"] < QUANTS[quant][1]:
        print(warn(f"  注意：{quant} 建议内存 ≥ {QUANTS[quant][1]} GB，本机只有 {info['ram_gb']:.0f} GB。"))
    return backend, quant


# ---------------------------------------------------------------- 3. install
def _llamacpp_asset_suffix(info):
    arch = "arm64" if info["arch"] in ("arm64", "aarch64") else "x64"
    if info["os"] == "Darwin":
        return f"-bin-macos-{arch}.tar.gz"
    if info["os"] == "Windows":
        return f"-bin-win-cpu-{arch}.zip"
    return f"-bin-ubuntu-{arch}.tar.gz"


def _open(url):
    req = urllib.request.Request(url, headers={"User-Agent": "humantalk-installer"})
    return urllib.request.urlopen(req, timeout=60)


def _download(url, dest: Path, label):
    tmp = dest.with_suffix(dest.suffix + ".part")
    with _open(url) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total and _TTY:
                print(f"\r  下载 {label}：{done / 1e9:5.2f} / {total / 1e9:.2f} GB ({100 * done / total:3.0f}%)", end="", flush=True)
    if _TTY:
        print()
    tmp.replace(dest)


def fetch_llamacpp(w, info):
    """Download a prebuilt llama.cpp (CPU build) from GitHub into the HumanTalk cache."""
    suffix = _llamacpp_asset_suffix(info)
    print(f"  从 GitHub 下载 llama.cpp 预编译包（*{suffix}）")
    if w.dry:
        print(dim("  （--dry-run：不执行）"))
        return "llama-server"
    if not w.confirm("  现在下载吗？"):
        return None
    with _open("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10") as r:
        releases = json.load(r)
    for rel in releases:
        asset = next((x for x in rel.get("assets", []) if x["name"].startswith("llama-") and x["name"].endswith(suffix)), None)
        if asset:
            break
    else:
        print(err("  没有找到适合本机的预编译包，请从 https://github.com/ggml-org/llama.cpp/releases 手动下载。"))
        return None
    root = config.cache_dir() / "llama.cpp" / rel["tag_name"]
    root.mkdir(parents=True, exist_ok=True)
    archive = root / asset["name"]
    _download(asset["browser_download_url"], archive, asset["name"])
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(root)
    else:
        with tarfile.open(archive) as t:
            if sys.version_info >= (3, 12):
                t.extractall(root, filter="data")
            else:
                t.extractall(root)
    archive.unlink()
    exe = next((p for p in root.rglob("*") if p.name in ("llama-server", "llama-server.exe") and p.is_file()), None)
    if not exe:
        print(err(f"  解压后没有找到 llama-server（{root}）。"))
        return None
    exe.chmod(exe.stat().st_mode | 0o111)
    print(ok(f"  已安装 llama-server：{exe}"))
    return str(exe)


def install_llamacpp(w, info):
    if info["llama_server"]:
        print(ok(f"  已有 llama-server：{info['llama_server']}"))
        return info["llama_server"]
    if info["os"] == "Darwin" and info["brew"]:
        if w.run(["brew", "install", "llama.cpp"], "用 Homebrew 安装 llama.cpp"):
            return shutil.which("llama-server") or ("llama-server" if w.dry else None)
    elif info["os"] == "Windows" and info["winget"]:
        if w.run(["winget", "install", "llama.cpp"], "用 winget 安装 llama.cpp"):
            return shutil.which("llama-server") or ("llama-server" if w.dry else None)
    return fetch_llamacpp(w, info)


def install_transformers(w, info):
    tf = info["transformers"]
    if info["torch"] and tf and tuple(int(x) for x in tf.split(".")[:2]) >= (5, 23):
        print(ok(f"  已满足：torch {info['torch']}，transformers {tf}"))
        return True
    return w.run([sys.executable, "-m", "pip", "install", *TRANSFORMERS_DEPS], "安装 transformers 依赖")


def install_ollama(w, info, quant):
    if not info["ollama"]:
        if info["os"] == "Darwin" and info["brew"]:
            if not w.run(["brew", "install", "ollama"], "用 Homebrew 安装 Ollama"):
                return False
        else:
            print(err("  没有找到 ollama 命令。请先从 https://ollama.com/download 安装，再重新运行 humantalk install。"))
            return False
    name = f"humantalk-12b-{quant}.gguf"
    gguf = config.cache_dir() / "models" / name
    endpoint = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    if gguf.exists():
        print(ok(f"  已有模型文件：{gguf}"))
    else:
        print(f"  下载模型文件 {name}（{QUANTS[quant][0]} GB）到 {gguf.parent}")
        if w.dry:
            print(dim("  （--dry-run：不执行）"))
        elif w.confirm("  现在下载吗？"):
            gguf.parent.mkdir(parents=True, exist_ok=True)
            _download(f"{endpoint}/{REPO}/resolve/main/{name}", gguf, name)
        else:
            return False
    # Ollama ignores the chat template inside the GGUF, so the system prompt goes into the Modelfile.
    modelfile = config.cache_dir() / "Modelfile"
    if not w.dry:
        modelfile.parent.mkdir(parents=True, exist_ok=True)
        modelfile.write_text(f'FROM {gguf}\n\nSYSTEM """{SYSTEM_PROMPT}"""\n\n'
                             "PARAMETER temperature 0\nPARAMETER num_ctx 16384\nPARAMETER num_predict 8192\n",
                             encoding="utf-8")
    return w.run(["ollama", "create", "humantalk", "-f", str(modelfile)], "在 Ollama 中创建 humantalk 模型")


def setup_server(w):
    url = w.a.server_url or w.text("服务地址", "http://127.0.0.1:8000/v1")
    model = w.a.model or w.text("模型名", "humantalk")
    if not w.dry:
        try:
            base = url.rstrip("/").removesuffix("/v1")
            with urllib.request.urlopen(base + "/v1/models", timeout=10) as r:
                print(ok(f"  服务可以访问（HTTP {r.status}）"))
        except Exception as e:
            print(warn(f"  暂时连不上 {url}（{e}）；设置仍会保存，服务启动后即可使用。"))
    return url, model


# ---------------------------------------------------------------- 4. self-test
def selftest(cfg, repo):
    from .cli import backend_from_config
    from .core import Polisher
    print(dim("  第一次运行会下载模型，可能需要较长时间……"))
    try:
        with Polisher(backend_from_config(cfg, repo=repo), progress=False) as p:
            out = p.polish(SELFTEST_IN).strip()
    except Exception as e:
        print(err(f"  自检失败：{e}"))
        return False
    print(f"  原文：{SELFTEST_IN}")
    print(f"  输出：{out}")
    good = (out and out != SELFTEST_IN and "64" in out and "可能" in out
            and 0.5 <= len(out) / len(SELFTEST_IN) <= 2 and not out.startswith(("润色后", "以下是")))
    print(ok("  自检通过。") if good else warn("  输出看起来不对，请参考 docs/USAGE.md 的“排错”一节。"))
    return good


# ---------------------------------------------------------------- main
def run(a):
    if not a.yes and not sys.stdin.isatty():
        sys.exit("[humantalk] error: not an interactive terminal; rerun with --yes and choose with "
                 "--backend / --quant / --skill (see humantalk install --help)")
    w = Wizard(a)
    print(bold("HumanTalk 安装向导") + (dim("（--dry-run：只演示，不执行、不保存）") if w.dry else ""))

    step(1, "扫描设备")
    info = scan()
    show_scan(info)

    step(2, "选择运行方式")
    backend, quant = choose(w, info)
    print(f"  → {bold(backend)}" + (f" · {quant}" if quant else ""))
    need = 25 if backend == "transformers" else (QUANTS[quant][0] + 1 if quant else 0)
    if need and info["disk_gb"] < need:
        print(warn(f"  注意：模型约需 {need:.0f} GB 磁盘空间，模型缓存所在磁盘只剩 {info['disk_gb']:.0f} GB；"
                   "可以用环境变量 HF_HOME 把缓存放到更大的磁盘。"))

    step(3, "安装依赖")
    cfg = {"backend": backend}
    if backend == "transformers":
        done = install_transformers(w, info)
    elif backend == "llamacpp":
        exe = install_llamacpp(w, info)
        done = bool(exe)
        cfg["quant"] = quant
        if exe and not shutil.which("llama-server") and exe != "llama-server":
            cfg["llama_server"] = exe
    elif backend == "ollama":
        done = install_ollama(w, info, quant)
        cfg = {"backend": "server", "server_url": OLLAMA_URL, "model": "humantalk"}
    else:
        url, model = setup_server(w)
        cfg = {"backend": "server", "server_url": url, "model": model}
        done = True
    if not w.dry:
        path = config.save(cfg)
        print(f"  设置已保存到 {path}；之后直接运行 humantalk polish 即可，命令行参数仍可覆盖。")

    step(4, "自检")
    if not done:
        print(warn("  依赖还没装好，跳过自检。装好后可以重新运行 humantalk install。"))
    elif w.dry or a.no_test:
        print(dim("  跳过。"))
    else:
        size = {"transformers": "约 23 GB"}.get(backend) or (f"{QUANTS[quant][0]} GB" if quant else "")
        if w.confirm(f"  现在润色一句测试文本吗？第一次会下载模型{f'（{size}）' if size else ''}", default=True):
            selftest(cfg, a.repo)

    step(5, "接入 Claude Code / Codex")
    skill = a.skill
    if skill is None:
        if info["agents"]:
            names = {"claude": "Claude Code", "codex": "Codex"}
            found = "、".join(names[t] for t in info["agents"])
            opts = [("auto", f"装到本机已有的 {found}"), ("none", "不用了")]
            skill = w.ask(f"检测到 {found}。要把 HumanTalk 装成 Skill 吗？装好后在对话里说“帮我润色”即可调用。", opts, "auto")
        else:
            print(dim("  没有检测到 Claude Code（~/.claude）或 Codex（~/.codex），跳过。以后可以运行 humantalk install-skill。"))
            skill = "none"
    if skill != "none":
        from .cli import install_skill
        targets = info["agents"] if skill == "auto" else (["claude", "codex"] if skill == "all" else [skill])
        if not targets:
            print(dim("  没有可安装的目标，跳过。"))
        elif w.dry:
            print(dim(f"  （--dry-run：将安装到 {', '.join(targets)}）"))
        else:
            for d in install_skill(targets):
                print(ok(f"  已安装 {d}"))
            print("  重启 Claude Code / Codex 后生效。")

    print(f"\n{bold('完成。')}现在可以运行：{bold('humantalk polish draft.md -o polished.md')}")
