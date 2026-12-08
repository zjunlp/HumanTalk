"""``humantalk serve``: run HumanTalk as a local OpenAI-compatible service that keeps the model loaded.

Two engines:

- ``vllm``: Linux with an NVIDIA GPU that has about 30 GB free; serves the bf16 weights, fastest.
- ``llamacpp``: ``llama-server`` with a GGUF; Mac, Windows, CPU and smaller GPUs.

The service runs in the background. Its state (pid, address, log) is kept in ``<cache>/serve.json`` so that
``humantalk serve`` (the console, or --status / --stop) finds it again, and so that ``humantalk polish`` uses it
automatically while it runs instead of loading the model on every call. It does not survive a reboot; run
``humantalk serve`` again (it reuses the settings saved by ``humantalk install``).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import config
from .backends import DEFAULT_QUANT, REPO, _no_proxy_for_localhost, find_llama_server
from .tui import t

VLLM_MIN_FREE_GB = 30      # 23.4 GB of bf16 weights plus room for a 16k-token KV cache
CONTEXT = 16384
DEFAULT_PORTS = {"vllm": 8000, "llamacpp": 8080}
ENGINE_LABELS = {"vllm": "vLLM", "llamacpp": "llama-server"}


# ───────────────────────────────────────────────────────────── where things are

def state_path() -> Path:
    return config.cache_dir() / "serve.json"


def log_path() -> Path:
    return config.cache_dir() / "serve.log"


def vllm_venv() -> Path:
    """The virtual environment `humantalk install` puts vLLM in, so its pinned torch cannot break anything else."""
    return config.cache_dir() / "vllm-venv"


def find_vllm(saved: str | None = None) -> str | None:
    if saved and Path(saved).is_file():
        return saved
    bin_dir = vllm_venv() / ("Scripts" if os.name == "nt" else "bin")
    for name in ("vllm", "vllm.exe"):
        if (bin_dir / name).is_file():
            return str(bin_dir / name)
    return shutil.which("vllm")


VLLM_MIN_VERSION = (0, 34)  # older releases break against the transformers version Gemma 4 needs


def vllm_versions(exe: str) -> tuple[str | None, str | None]:
    """(vllm, transformers) versions installed in the Python environment a ``vllm`` executable belongs to."""
    py = None
    try:
        first = Path(exe).read_text(encoding="utf-8", errors="ignore").split("\n", 1)[0]
        if first.startswith("#!") and "env" not in first.split()[0]:
            py = first[2:].split()[0]
    except (OSError, IndexError):
        pass
    py = py or str(Path(exe).with_name("python.exe" if os.name == "nt" else "python"))
    code = "import importlib.metadata as m\nfor n in ('vllm', 'transformers'):\n    print(m.version(n))"
    try:
        out = subprocess.run([py, "-c", code], capture_output=True, text=True, timeout=60).stdout.split()
    except Exception:
        return None, None
    return (out + [None, None])[0], (out + [None, None])[1]


def version_tuple(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3])


def is_managed_vllm(exe: str | None) -> bool:
    return bool(exe) and vllm_venv() in Path(exe).parents


def nvidia_gpus() -> list[tuple[str, float, float]]:
    """[(index, total_gb, free_gb)] of the GPUs this process may use (honours CUDA_VISIBLE_DEVICES)."""
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.check_output(["nvidia-smi", "--query-gpu=index,memory.total,memory.free",
                                       "--format=csv,noheader,nounits"], text=True, timeout=15)
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        idx, total, free = [x.strip() for x in line.split(",")]
        gpus.append((idx, float(total) / 1024, float(free) / 1024))
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible is not None:
        keep = [v.strip() for v in visible.split(",") if v.strip()]
        gpus = [g for g in gpus if g[0] in keep]
    return gpus


def best_gpu() -> tuple[str, float, float] | None:
    """The GPU with the most free memory, if it has enough for vLLM."""
    gpus = sorted(nvidia_gpus(), key=lambda g: -g[2])
    return gpus[0] if gpus and gpus[0][2] >= VLLM_MIN_FREE_GB else None


def vllm_possible() -> bool:
    return sys.platform.startswith("linux") and best_gpu() is not None


def port_free(host: str, port: int) -> bool:
    with socket.socket() as s:
        if os.name != "nt":  # servers set it too, so a port in TIME_WAIT after a stop counts as free
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_port(host: str, start: int) -> int:
    for port in range(start, start + 50):
        if port_free(host, port):
            return port
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


# ───────────────────────────────────────────────────────────── the command line of each engine

def build_command(spec: dict) -> tuple[list[str], dict]:
    """(command, extra environment) that starts the service described by ``spec``."""
    engine, host, port = spec["engine"], spec.get("host", "127.0.0.1"), int(spec["port"])
    repo = spec.get("repo") or REPO
    if engine == "vllm":
        exe = find_vllm(spec.get("vllm"))
        if not exe:
            raise RuntimeError(t("未找到 vLLM：请运行 humantalk install 并选择“部署本地服务”，或通过 --vllm 指定路径",
                                 "vLLM not found: run humantalk install and choose “Local service”, or give --vllm"))
        gpu = spec.get("gpu")
        gpus = {g[0]: g for g in nvidia_gpus()}
        chosen = gpus.get(str(gpu)) if gpu is not None else best_gpu()
        if not chosen:
            have = t("，", ", ").join(t(f"GPU {i} 空闲 {f:.0f} GB", f"GPU {i}: {f:.0f} GB free") for i, _, f in gpus.values()) \
                or t("没有 NVIDIA 显卡", "no NVIDIA GPU")
            raise RuntimeError(t(f"vLLM 需要一张空闲约 {VLLM_MIN_FREE_GB} GB 的显卡（本机：{have}）；"
                                 "请释放一张显卡、通过 --gpu 指定，或改用 --engine llamacpp",
                                 f"vLLM needs a GPU with about {VLLM_MIN_FREE_GB} GB free ({have}); free one up, "
                                 "pass --gpu, or use --engine llamacpp"))
        idx, total, free = chosen
        util = min(0.9, (free - 1.5) / total)  # vLLM refuses to start if it asks for more than is free
        cmd = [exe, "serve", repo, "--served-model-name", "humantalk", "--max-model-len", str(CONTEXT),
               "--limit-mm-per-prompt", json.dumps({"image": 0, "audio": 0, "video": 0}),
               "--gpu-memory-utilization", f"{util:.2f}", "--host", host, "--port", str(port)]
        return cmd, {"CUDA_VISIBLE_DEVICES": idx}
    if engine == "llamacpp":
        exe = find_llama_server(spec.get("llama_server"))
        if not exe:
            raise RuntimeError(t("未找到 llama-server：请运行 humantalk install 安装，或通过 --llama-server 指定路径",
                                 "llama-server not found: run humantalk install, or give --llama-server"))
        quant = spec.get("quant") or DEFAULT_QUANT
        local = Path(repo).expanduser()
        if spec.get("gguf"):
            model = ["-m", spec["gguf"]]
        elif local.is_dir():
            model = ["-m", str(local / f"humantalk-12b-{quant}.gguf")]
        else:
            model = ["-hf", f"{repo}:{quant}"]
        cmd = [exe, *model, "--host", host, "--port", str(port), "-c", str(CONTEXT), "--jinja",
               "--alias", "humantalk"]
        return cmd, {}
    raise ValueError(f"unknown engine {engine!r}")


def url_of(spec_or_state: dict) -> str:
    host = spec_or_state.get("host", "127.0.0.1")
    return f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{spec_or_state['port']}/v1"


# ───────────────────────────────────────────────────────────── processes

def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a child of this very process that has exited but not been reaped
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True


def healthy(url: str, timeout: float = 3) -> bool:
    try:
        with _no_proxy_for_localhost(url):
            with urllib.request.urlopen(url.rstrip("/") + "/models", timeout=timeout) as r:
                return r.status == 200
    except Exception:
        return False


def load_state() -> dict | None:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def status() -> dict | None:
    """The service state with ``running`` / ``ready`` filled in, or None if none was started."""
    st = load_state()
    if not st:
        return None
    st["running"] = _alive(st["pid"])
    st["ready"] = st["running"] and healthy(st["url"])
    return st


def running_url() -> str | None:
    """The address of a local service that is up and answering, if any (cheap when none was started)."""
    st = load_state()
    if st and _alive(st["pid"]) and healthy(st["url"], timeout=2):
        return st["url"]
    return None


def log_tail(path: Path | None = None, n: int = 1) -> str:
    try:
        with open(path or log_path(), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 8192))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    lines = [s.strip() for s in re.split(r"[\r\n]+", re.sub(r"\033\[[0-9;?]*[A-Za-z]", "", data)) if s.strip()]
    lines = ["".join(ch for ch in s if ch.isprintable()) for s in lines[-n:]]
    return "\n".join(lines)


def log_error(path: Path) -> str:
    """The line of a crashed service's log that says what went wrong (the last error line), else its last line."""
    tail = log_tail(path, 60).splitlines()
    for line in reversed(tail):
        if re.search(r"(Error|Exception|error:|ERROR|Traceback|out of memory)", line):
            return re.sub(r"^\(\w+ pid=\d+\)\s*", "", line)[:400]
    return tail[-1][:400] if tail else ""


def start(spec: dict) -> dict:
    """Start the service in the background and return its state (without waiting for it to be ready)."""
    st = status()
    if st and st["running"]:
        raise RuntimeError(t(f"已有一个 HumanTalk 本地服务正在运行（{st['url']}，pid {st['pid']}）；"
                             "请先在 humantalk serve 中停止（或运行 humantalk serve --stop）",
                             f"a HumanTalk local service is already running ({st['url']}, pid {st['pid']}); "
                             "stop it first in humantalk serve (or run humantalk serve --stop)"))
    host = spec.get("host", "127.0.0.1")
    if not port_free(host, int(spec["port"])):
        raise RuntimeError(t(f"端口 {spec['port']} 已被占用，请通过 --port 指定其他端口", f"port {spec['port']} is taken; pass another --port"))
    cmd, extra_env = build_command(spec)
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **extra_env}
    kw = dict(stdin=subprocess.DEVNULL, stdout=open(log, "w"), stderr=subprocess.STDOUT, env=env)
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
    else:
        kw["start_new_session"] = True  # keeps running after this terminal closes; stopped as a group
    try:
        proc = subprocess.Popen(cmd, **kw)
    except OSError as e:
        raise RuntimeError(t(f"无法运行 {cmd[0]}：{e}", f"cannot run {cmd[0]}: {e}")) from e
    st = {"pid": proc.pid, "engine": spec["engine"], "url": url_of(spec), "host": host, "port": int(spec["port"]),
          "log": str(log), "command": cmd, "env": extra_env, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    state_path().write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return st


def wait_ready(st: dict, timeout: float = 4 * 3600) -> None:
    """Block until the service answers. Raises RuntimeError (with the end of the log) if it dies or times out."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _alive(st["pid"]):
            raise RuntimeError(t(f"服务在启动过程中退出：{log_error(Path(st['log']))}\n    完整日志：{st['log']}",
                                 f"the service exited while starting: {log_error(Path(st['log']))}\n    full log: {st['log']}"))
        if healthy(st["url"]):
            return
        time.sleep(2)
    raise RuntimeError(t(f"服务在 {timeout / 60:.0f} 分钟内未能就绪；日志：{st['log']}",
                         f"the service was not ready within {timeout / 60:.0f} minutes; log: {st['log']}"))


def stop(timeout: float = 60) -> dict | None:
    """Stop the background service. Returns its old state, or None when nothing was running."""
    st = load_state()
    if not st:
        return None
    pid = st["pid"]
    if _alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)  # the whole group: vLLM runs its engine in child processes
            except ProcessLookupError:
                pass
            deadline = time.time() + timeout
            while _alive(pid) and time.time() < deadline:
                time.sleep(0.5)
            if _alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    state_path().unlink(missing_ok=True)
    return st


# ───────────────────────────────────────────────────────────── `humantalk serve`

def spec_from(a, cfg: dict) -> dict:
    """What to serve: command-line flags, else what `humantalk install` saved, else a sensible default."""
    saved = dict(cfg.get("serve") or {})
    engine = a.engine or saved.get("engine") or ("vllm" if vllm_possible() and find_vllm() else "llamacpp")
    if a.engine and a.engine != saved.get("engine"):
        saved = {}
    spec = {**saved, "engine": engine}
    spec["host"] = a.host or saved.get("host") or "127.0.0.1"
    spec["repo"] = a.repo or saved.get("repo") or cfg.get("repo") or REPO
    if engine == "vllm" and a.vllm:
        spec["vllm"] = a.vllm
    if engine == "llamacpp":
        spec["quant"] = a.quant or saved.get("quant") or cfg.get("quant") or DEFAULT_QUANT
        spec["llama_server"] = a.llama_server or saved.get("llama_server") or cfg.get("llama_server")
    if a.gpu is not None:
        spec["gpu"] = a.gpu
    port = a.port or saved.get("port")
    if not a.port and (not port or not port_free(spec["host"], int(port))):
        port = pick_port(spec["host"], DEFAULT_PORTS[engine])  # the saved port may be taken by now
    spec["port"] = int(port)
    return spec


def start_and_wait(spec: dict, cfg: dict) -> dict:
    """Start the service, wait (with a spinner) until it answers, and remember it in the settings.
    On failure or Ctrl+C the half-started service is stopped and the exception propagates."""
    from . import tui
    st = start(spec)
    label = ENGINE_LABELS[spec["engine"]]
    tui.say("info", t(f"启动 {label}：", f"starting {label}: ") + tui.dim(' '.join(st['command'])))
    local = Path(spec["repo"]).expanduser().exists()  # a model directory saved by `humantalk install`
    waiting = (t("加载模型，通常需要 1–3 分钟", "loading the model, usually 1–3 min") if local
               else t("首次运行需下载模型，可能需要数分钟至数十分钟", "the first run downloads the model; minutes to an hour"))
    try:
        with tui.Spinner(t(f"正在启动 {label}（{waiting}）", f"Starting {label} ({waiting})"), detail=lambda: log_tail(Path(st["log"]))):
            wait_ready(st)
    except BaseException:
        stop()
        raise
    remembered = {k: v for k, v in spec.items() if v is not None}
    updated = {**cfg, "serve": remembered}  # next time `humantalk serve` alone starts the same thing
    if cfg.get("backend") == "server" and cfg.get("serve"):
        updated["server_url"] = st["url"]  # the port may have changed
    if updated != cfg:
        config.save(updated)
    return st


def saved_service_down(cfg: dict) -> bool:
    """The settings say "use the local service" (from `humantalk install`), but it is not running."""
    return cfg.get("backend") == "server" and bool(cfg.get("serve")) and running_url() is None


def spec_from_settings(cfg: dict) -> dict:
    """What `humantalk serve` with no flags would start."""
    from types import SimpleNamespace
    none = SimpleNamespace(engine=None, host=None, repo=None, quant=None, llama_server=None, vllm=None, gpu=None, port=None)
    return spec_from(none, cfg)


def run_cli(a) -> int:
    from . import tui
    if a.stop:
        st = stop()
        tui.say("ok", t(f"已停止本地服务（{st['url']}）。", f"stopped the local service ({st['url']}).")) if st \
            else tui.say("info", t("当前没有正在运行的本地服务。", "no local service is running."))
        return 0
    if a.status:
        st = status()
        if not st:
            tui.say("info", t("当前没有正在运行的本地服务，可运行 humantalk serve 启动。", "no local service is running; start one with humantalk serve."))
            return 1
        if not st["running"]:
            tui.say("warn", t(f"本地服务已退出（上次启动于 {st['started']}）。日志：{st['log']}",
                              f"the local service has exited (started {st['started']}). Log: {st['log']}"))
            print(tui.dim(log_tail(Path(st["log"]), 5)))
            return 1
        state = tui.green(t("可用", "ready")) if st["ready"] else tui.yellow(t("正在启动", "starting"))
        print(f"  {tui.bold(ENGINE_LABELS[st['engine']])}  {st['url']}  {state}")
        print(tui.dim(t(f"  pid {st['pid']} · 启动于 {st['started']} · 日志 {st['log']}",
                        f"  pid {st['pid']} · started {st['started']} · log {st['log']}")))
        return 0 if st["ready"] else 1

    cfg = config.load()
    if a.restart:
        stop()
    try:
        st = start_and_wait(spec_from(a, cfg), cfg)
    except KeyboardInterrupt:
        print()
        tui.say("warn", t("已取消，服务已停止。", "Cancelled; the service is stopped."))
        return 130
    except RuntimeError as e:
        tui.say("fail", str(e))
        return 1
    tui.say("ok", t(f"本地服务已就绪：{tui.bold(st['url'])}（模型名 humantalk）",
                    f"local service ready: {tui.bold(st['url'])} (model name humantalk)"))
    print(tui.dim(t("  服务在后台运行，humantalk polish（包括浏览器界面）将自动使用该服务。"
                    "可在 humantalk serve 中查看状态或停止服务；重启计算机后需重新启动。",
                    "  It runs in the background and humantalk polish (the browser page too) uses it automatically; "
                    "humantalk serve shows its status and stops it; start it again after a reboot.")))
    if a.foreground:
        tui.say("info", t("按 Ctrl+C 停止服务。", "Ctrl+C stops the service."))
        try:
            while _alive(st["pid"]):
                time.sleep(1)
        except KeyboardInterrupt:
            stop()
            print()
            tui.say("ok", t("已停止本地服务。", "Stopped the local service."))
    return 0


# ───────────────────────────────────────────────────────────── `humantalk serve` in a terminal: the console

def _uptime(started: str) -> str:
    try:
        from . import tui
        return tui.duration(time.time() - time.mktime(time.strptime(started, "%Y-%m-%d %H:%M:%S")))
    except (ValueError, OverflowError):
        return "?"


def _engine_label(spec: dict) -> str:
    if spec.get("engine") == "vllm":
        return "vLLM · bf16"
    return "llama-server · GGUF" + (f" · {spec['quant']}" if spec.get("quant") else "")


def console(a) -> int:
    """A full-screen console: the state of the local service on top, and what can be done with it below
    (start, stop, restart, read the log), so nobody needs to remember --status / --stop."""
    from . import __version__, tui
    cfg = config.load()
    planned = spec_from_settings(cfg)
    message = ""
    tui.fullscreen(True)
    try:
        while True:
            st = status()
            tui.page(t("本地服务控制台", "Local service console"), __version__)
            if st and st["running"] and st["ready"]:
                state, running = tui.green("● " + t("运行中", "running")), True
            elif st and st["running"]:
                state, running = tui.yellow("◐ " + t("正在启动", "starting")), True
            elif st:
                state, running = tui.red("✖ " + t("已退出", "exited")), False
            else:
                state, running = tui.dim("○ " + t("未运行", "not running")), False
            spec = cfg.get("serve") or planned
            rows = [(t("状态", "State"), state),
                    (t("引擎", "Engine"), _engine_label({**spec, "engine": (st or spec)["engine"]})),
                    (t("地址", "Address"), (st["url"] if st and running else url_of(planned)) + "   "
                     + tui.dim(t("模型名 humantalk，OpenAI 兼容接口", "model humantalk, OpenAI-compatible API"))),
                    (t("模型", "Model"), spec.get("gguf") or spec.get("repo") or REPO)]
            if st and running:
                rows.append((t("进程", "Process"), t(f"pid {st['pid']} · 启动于 {st['started']} · 已运行 {_uptime(st['started'])}",
                                                     f"pid {st['pid']} · started {st['started']} · up {_uptime(st['started'])}")))
            rows.append((t("日志", "Log"), str(log_path())))
            col = max(tui.width(k) for k, _ in rows) + 3
            tui.panel(t("服务状态", "Status"), [tui.dim(tui.pad(k, col)) + v for k, v in rows])
            if not cfg.get("serve"):
                print("  " + tui.dim(t("尚未通过安装向导配置本地服务，将按当前设备自动选择引擎。",
                                       "The setup wizard has not configured a local service; the engine is picked for this computer.")))
            if message:
                print("  " + message)
                message = ""
            print()
            opts = ([("stop", t("停止服务", "Stop the service")), ("restart", t("重启服务", "Restart the service"))] if running
                    else [("start", t("启动服务", "Start the service"),
                           t("首次启动需加载模型，通常需要 1–3 分钟", "loading the model usually takes 1–3 min"))])
            if log_path().exists():
                opts.append(("log", t("查看日志", "Show the log"), t("最近 30 行", "last 30 lines")))
            opts += [("refresh", t("刷新状态", "Refresh")), ("quit", t("退出控制台", "Leave the console"),
                                                             t("服务在后台继续运行" if running else "", "the service keeps running" if running else ""))]
            try:
                choice = tui.select(t("请选择操作", "Select an action"), opts, opts[0][0], back=False, recommend=False)
            except KeyboardInterrupt:
                choice = "quit"
            if choice == "quit":
                break
            if choice == "refresh":
                continue
            if choice == "log":
                tui.page(t("服务日志", "Service log"), __version__)
                tui.panel(str(log_path()), [tui.dim(line) for line in (log_tail(n=30) or "").splitlines()] or [t("（日志为空）", "(empty)")])
                try:
                    tui.select("", [("back", t("返回控制台", "Back to the console"))], "back", back=False, recommend=False)
                except KeyboardInterrupt:
                    pass
                continue
            if choice in ("stop", "restart"):
                with tui.Spinner(t("正在停止服务", "Stopping the service")):
                    stop()
                message = tui.green(tui.SYM["ok"]) + " " + t("服务已停止。", "The service is stopped.")
            if choice in ("start", "restart"):
                try:
                    st = start_and_wait(spec_from_settings(config.load()), config.load())
                    cfg = config.load()
                    message = tui.green(tui.SYM["ok"]) + " " + t(f"服务已就绪：{st['url']}", f"The service is ready: {st['url']}")
                except KeyboardInterrupt:
                    message = tui.yellow(tui.SYM["warn"]) + " " + t("已取消启动，服务已停止。", "Start cancelled; the service is stopped.")
                except RuntimeError as e:
                    message = tui.red(tui.SYM["fail"]) + " " + str(e)
    finally:
        tui.fullscreen(False)
    st = status()
    if st and st["running"]:
        tui.say("ok", t(f"本地服务运行中：{st['url']}", f"The local service is running: {st['url']}"))
    else:
        tui.say("info", t("本地服务未运行。", "The local service is not running."))
    return 0
