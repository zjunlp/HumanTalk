"""Command line: ``humantalk polish draft.md -o polished.md``.

Everything printed follows the language chosen in `humantalk install` (saved in the settings as "lang"); before
that, the system language. The bare `humantalk` page is bilingual until a language has been chosen.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from . import __version__, config, tui
from .backends import (DEFAULT_QUANT, REPO, GenerationError, LlamaCppBackend, ServerBackend,
                       TransformersBackend, auto_backend, cuda_free_memory_gb, find_llama_server)
from .core import Polisher
from .textfix import fix_lookalikes
from .tui import t


def fail(msg: str, code: int = 1):
    """Exit with ``[humantalk] 错误：…`` / ``[humantalk] error: …`` on standard error."""
    sys.exit(f"[humantalk] {t('错误：', 'error: ')}{msg}")


def backend_from_config(cfg: dict, repo: str | None = None, backend=None, quant=None, gguf=None, server_bin=None,
                        server_url=None, model=None):
    """Explicit arguments win; otherwise use what `humantalk install` saved; otherwise pick automatically.

    ``repo`` (or the saved ``repo``) is a Hugging Face repository or a local directory holding the release files.
    """
    repo = repo or cfg.get("repo") or REPO
    if server_url:
        return ServerBackend(server_url, model=model or "humantalk")
    if not (backend or gguf):  # a service started by `humantalk serve` already has the model loaded: use it
        from . import serve
        url = serve.running_url()
        if url:
            return ServerBackend(url, model="humantalk")
        if cfg.get("serve") and cfg.get("backend") == "server":
            raise RuntimeError(t("本地服务未运行（重启计算机后不会自动启动）；请运行 humantalk serve 启动",
                                 "the local HumanTalk service is not running (it does not start again by itself "
                                 "after a reboot); start it with humantalk serve"))
    backend = backend or ("llamacpp" if gguf else None) or cfg.get("backend") or "auto"
    if backend == "server":
        if not cfg.get("server_url"):
            raise RuntimeError(t("设置中缺少服务地址（server_url）；请重新运行 humantalk install",
                                 "the saved settings say 'server' but have no server_url; rerun humantalk install"))
        return ServerBackend(cfg["server_url"], model=model or cfg.get("model") or "humantalk")
    # A GGUF picked during `humantalk install` (a local file) is used unless another --quant is asked for.
    kw = dict(repo=repo, quant=quant or cfg.get("quant") or DEFAULT_QUANT, gguf=gguf or (None if quant else cfg.get("gguf")),
              server_bin=server_bin or cfg.get("llama_server"))
    if backend == "transformers":
        return TransformersBackend(repo=repo)
    if backend == "llamacpp":
        return LlamaCppBackend(**kw)
    return auto_backend(**kw)


def _backend(a):
    return backend_from_config(config.load(), repo=a.repo, backend=a.backend, quant=a.quant, gguf=a.gguf,
                               server_bin=a.llama_server, server_url=a.server_url, model=a.model)


# ───────────────────────────────────────────────────────────── commands

def cmd_polish(a):
    """A file or piped text is polished on the command line. Typed alone in a terminal (no file, nothing piped
    in, no command-line-only option), `humantalk polish` opens the polishing page in the browser instead."""
    if a.browser or (a.input is None and sys.stdin.isatty() and not (a.output or a.json or a.no_split or a.quiet)):
        return cmd_preview(a)
    try:
        text = sys.stdin.read() if a.input in (None, "-") else Path(a.input).read_text(encoding="utf-8")
    except FileNotFoundError:
        fail(t(f"找不到文件 {a.input}", f"file not found: {a.input}"))
    except IsADirectoryError:
        fail(t(f"{a.input} 是目录，请指定文件", f"{a.input} is a directory; give a file"))
    except UnicodeDecodeError:
        fail(t(f"{a.input} 不是 UTF-8 编码的文本，请另存为 UTF-8 后重试", f"{a.input} is not UTF-8 text; save it as UTF-8"))
    if not text.strip():
        fail(t("输入为空", "the input is empty"))
    text, fixed = fix_lookalikes(text)  # e.g. ⽂ (U+2F42) for 文 in text copied from a PDF
    if fixed and not a.quiet:
        print("[humantalk] " + t(f"已将 {fixed} 处异体或不可见字符（多见于从 PDF 复制的文本）替换为常规字符",
                                 f"replaced {fixed} look-alike or invisible character(s), as left by copying from a PDF"),
              file=sys.stderr)
    with Polisher(_backend(a), max_chars=a.max_chars, split=not a.no_split, retry=not a.no_retry,
                  progress=not a.quiet) as p:
        result = p.polish(text)
        summary = p.summary()
    # Write only after the whole document succeeded, so a failure never leaves a half-written file.
    if a.output:
        Path(a.output).write_text(result, encoding="utf-8")
    if a.json:
        report = {"input": a.input or "-", "output": a.output, **summary}
        if not a.output:
            report["text"] = result
        print(json.dumps(report, ensure_ascii=False, indent=1))
    elif not a.output:
        sys.stdout.write(result)
    if summary["kept_original"]:
        n = summary["kept_original"]
        print("[humantalk] " + t(f"注意：有 {n} 段未能润色，已保留原文；详情可用 --json 查看",
                                 f"warning: {n} chunk(s) kept their original text; see --json for details"),
              file=sys.stderr)


def cmd_doctor(a):
    from .serve import find_vllm, status
    yes, no = tui.green(tui.SYM["ok"]), tui.dim(tui.SYM["fail"])
    rows = [("HumanTalk", __version__), ("Python", sys.version.split()[0])]
    try:
        import torch
        import transformers
        rows.append(("PyTorch", f"{yes} torch {torch.__version__} · transformers {transformers.__version__}"))
    except ImportError:
        rows.append(("PyTorch", f"{no} " + t("未安装（无法使用 transformers）", "not installed (no transformers backend)")))
    gb = cuda_free_memory_gb()
    rows.append(("GPU", t(f"空闲显存 {gb:.1f} GB", f"{gb:.1f} GB free")
                 + (t("（足够运行 transformers）", " (enough for transformers)") if gb >= 28 else "")))
    cfg = config.load()
    found = find_llama_server()
    rows.append(("llama-server", f"{yes} {found}" if found else f"{no} " + t("未找到", "not found")))
    vllm = find_vllm((cfg.get("serve") or {}).get("vllm"))
    rows.append(("vLLM", f"{yes} {vllm}" if vllm else f"{no} " + t("未找到", "not found")))
    st = status()
    if st:
        state = (t("运行中", "running") if st["ready"] else t("正在启动", "starting") if st["running"]
                 else t("已退出", "exited"))
        rows.append((t("本地服务", "Local service"), f"{st['engine']} · {st['url']} · {state}"))
    else:
        rows.append((t("本地服务", "Local service"), t("未启动", "not started")))
    rows.append((t("设置文件", "Settings"), str(config.config_path()) if cfg else t("尚无，请运行 humantalk install",
                                                                               "none yet; run humantalk install")))
    col = max(tui.width(k) for k, _ in rows) + 3
    tui.panel(t("运行环境", "Environment"), [tui.dim(tui.pad(k, col)) + v for k, v in rows])
    if cfg:
        tui.panel(t("已保存的设置", "Saved settings"),
                  [tui.dim(tui.pad(k, col)) + (json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v))
                   for k, v in cfg.items()])


SKILL_NAME = "humantalk"


def _agent_homes():
    """Config directories of the agents we can install the Skill into (both honour their usual env overrides)."""
    return {"claude": Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser(),
            "codex": Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()}


def _is_our_skill(d: Path) -> bool:
    f = d / "SKILL.md"
    return f.is_file() and f"name: {SKILL_NAME}" in f.read_text(encoding="utf-8", errors="ignore")[:500]


def _skill_dests(targets, directory=None):
    homes = _agent_homes()
    if directory:
        return [Path(directory).expanduser() / SKILL_NAME]
    return [homes[k] / "skills" / SKILL_NAME for k in targets]


def install_skill(targets, directory=None, force=False):
    """Copy the packaged Skill into each target; returns the directories written."""
    from importlib.resources import files
    src = files("humantalk") / "skill"
    written = []
    for d in _skill_dests(targets, directory):
        # Re-running updates our own Skill in place; anything else at that path is left alone unless force.
        if d.exists() and not _is_our_skill(d) and not force:
            raise RuntimeError(t(f"{d} 已存在且不是 HumanTalk Skill；如需覆盖，请加 --force",
                                 f"{d} exists and is not the HumanTalk Skill; pass --force to overwrite it"))
        d.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and f.name.endswith(".md"):
                (d / f.name).write_bytes(f.read_bytes())
        written.append(d)
    return written


def cmd_install_skill(a):
    """`humantalk install --skill [target]` (also the old `install-skill`): only the Skill, no setup wizard."""
    homes = _agent_homes()
    if a.target == "auto" and not a.dir:
        targets = [k for k, h in homes.items() if h.is_dir()]
        if not targets:
            fail(t(f"未找到 {homes['claude']} 或 {homes['codex']}；请用 --target claude、--target codex 或 --dir <Skill 目录> 指定",
                   f"found neither {homes['claude']} nor {homes['codex']}; "
                   "pass --target claude, --target codex, or --dir <skills directory>"))
    else:
        targets = list(homes) if a.target in ("all", "auto") else [a.target]
    if a.uninstall:
        for d in _skill_dests(targets, a.dir):
            if _is_our_skill(d):
                shutil.rmtree(d)
                tui.say("ok", t(f"已删除 {d}", f"removed {d}"))
            else:
                tui.say("info", t(f"{d} 中没有 HumanTalk Skill", f"nothing to remove at {d}"))
        return
    for d in install_skill(targets, a.dir, a.force):
        tui.say("ok", t(f"已安装 {d}", f"installed {d}"))
    tui.say("info", t("重启 Claude Code / Codex 后，在对话中提出润色请求（如“帮我润色这段”）即可调用。",
                      "Restart Claude Code / Codex, then ask it to polish Chinese text (e.g. 帮我润色这段)."))


def cmd_install(a):
    if a.skill is not None or a.uninstall or a.skill_dir:  # only the Skill
        a.target, a.dir = a.skill or "auto", a.skill_dir
        return cmd_install_skill(a)
    from .installer import run
    run(a)


def cmd_serve(a):
    from .serve import console, run_cli
    flags = (a.start, a.status, a.stop, a.restart, a.foreground, a.engine, a.repo, a.quant, a.llama_server, a.vllm,
             a.gpu, a.host, a.port)
    if not any(flags) and tui.interactive():
        code = console(a)  # `humantalk serve` alone, typed in a terminal: the service console
    else:
        code = run_cli(a)
    if code:
        sys.exit(code)


def cmd_preview(a):
    """In order: start the local service if the settings use one and it is down, load the model, and only then
    open the port and the browser, so the page is usable the moment it appears."""
    from . import serve
    from .preview import run
    if a.max_chars < 1:
        fail(t("--max-chars 必须为正数", "--max-chars must be positive"))
    cfg = config.load()
    started = False
    try:
        if not (a.backend or a.server_url or a.gguf) and serve.saved_service_down(cfg):
            tui.say("info", t("当前设置使用本地服务，但服务未运行，正在先行启动。",
                              "The settings use the local service, which is not running: starting it first."))
            st = serve.start_and_wait(serve.spec_from_settings(cfg), cfg)
            tui.say("ok", t(f"本地服务已就绪：{st['url']}", f"local service ready: {st['url']}"))
            started = True
        # Let transformers show its own download progress only when the weights are not on this computer yet.
        repo = a.repo or cfg.get("repo")
        kind = a.backend or (None if a.server_url or a.gguf else cfg.get("backend")) or "auto"
        show = (kind in ("transformers", "auto") and not a.server_url and not (repo and Path(repo).expanduser().exists())
                and serve.running_url() is None)
        run(lambda: _backend(a), max_chars=a.max_chars, retry=not a.no_retry, history=not a.no_history,
            host=a.host, port=a.port, open_browser=not a.no_browser, show_progress=show)
    except KeyboardInterrupt:
        print()
        tui.say("warn", t("已取消。", "Cancelled."))
        sys.exit(130)
    finally:
        if started and serve.running_url():
            tui.say("info", t("本地服务仍在后台运行，humantalk polish 将继续使用该服务；可通过 humantalk serve 管理。",
                              "The local service keeps running for humantalk polish; manage it with humantalk serve."))


def _add_browser_args(q):
    """Options of the browser page (`humantalk polish` typed alone in a terminal)."""
    q.add_argument("--host", default="127.0.0.1",
                   help=t("浏览器界面：监听地址（默认 127.0.0.1，仅本机可访问）",
                          "browser page: address to listen on (default 127.0.0.1: only this computer can open it)"))
    q.add_argument("--port", type=int, default=7860, help=t("浏览器界面：端口（默认 7860；被占用时顺延）",
                                                            "browser page: port (default 7860; the next free one if it is taken)"))
    q.add_argument("--no-browser", action="store_true", help=t("浏览器界面：不自动打开浏览器，只显示地址",
                                                               "browser page: do not open the browser, just print the address"))
    q.add_argument("--no-history", action="store_true", help=t("浏览器界面：润色记录只保存在内存中",
                                                               "browser page: keep the history in memory only"))


# ───────────────────────────────────────────────────────────── the bare `humantalk` page

def _commands():
    """(command, 中文, English)."""
    return [
        ("install", "安装向导", "Setup wizard"),
        ("polish", "润色文本：浏览器图形界面或命令行输入", "Polish text: in the browser or on the command line"),
        ("serve", "本地服务控制台：查看状态，启动或停止服务", "Local service console: status, start, stop"),
        ("doctor", "查看本机运行环境和已保存的设置", "Show this computer's environment and saved settings"),
    ]


def _examples():
    return [
        ("humantalk install", "首次使用或更改配置", "First-time setup or change settings"),
        ("humantalk polish", "浏览器界面", "Browser page"),
        ("humantalk polish draft.md -o polished.md", "润色文件", "Polish a file"),
        ("cat draft.md | humantalk polish", "润色标准输入", "Polish stdin"),
        ("humantalk install --skill", "接入 Claude Code / Codex", "Add to Claude Code / Codex"),
        ("humantalk serve", "管理本地服务", "Manage the local service"),
    ]


def print_home():
    """`humantalk` alone (or -h / --help): the logo and every command. In the language chosen at install time;
    in both languages while none has been chosen."""
    both = not config.load().get("lang")

    def say2(zh, en):  # one language, or "中文 English"
        return f"{zh} {en}" if both else t(zh, en)
    tui.banner(__version__)
    print()
    w = 12 if both else 10
    print(f"  {tui.dim(tui.pad(say2('用法', 'Usage'), w))}{tui.bold('humantalk')} "
          f"{tui.cyan('<' + say2('命令', 'command') + '>')} {tui.dim('[' + say2('选项', 'options') + ']')}")
    print()
    cmds = _commands()
    col = max(len(c) for c, _, _ in cmds) + 3
    rows = []
    for cmd, zh, en in cmds:
        rows.append(tui.cyan(tui.bold(cmd.ljust(col))) + (zh if both else t(zh, en)))
        if both:
            rows.append(" " * col + tui.dim(en))
    tui.panel(say2("命令", "Commands"), rows)
    print()
    ex = _examples()
    col = max(len(c) for c, _, _ in ex) + 3
    tui.panel(say2("示例", "Examples"),
              [c.ljust(col) + (zh + tui.dim(f" · {en}") if both else tui.dim(t(zh, en))) for c, zh, en in ex])
    print()
    print(f"  {tui.dim(tui.pad(say2('全部选项', 'Options'), 20 if both else w))}humantalk "
          f"{tui.cyan('<' + say2('命令', 'command') + '>')} --help")
    print(f"  {tui.dim(tui.pad(say2('使用说明', 'Docs'), 20 if both else w))}https://github.com/zjunlp/HumanTalk/blob/main/docs/USAGE.md")
    print()


# ───────────────────────────────────────────────────────────── argument parsing

_ARGPARSE_ZH = {  # argparse's own words (it looks them up through argparse._ at run time)
    "usage: ": "用法：", "options": "选项", "positional arguments": "位置参数",
    "show this help message and exit": "显示此帮助信息并退出", "show program's version number and exit": "显示版本号并退出",
    "%(prog)s: error: %(message)s\n": "%(prog)s：错误：%(message)s\n",
    "the following arguments are required: %s": "缺少必需的参数：%s",
    "invalid choice: %(value)r (choose from %(choices)s)": "无效的选项：%(value)r（可选：%(choices)s）",
    "unrecognized arguments: %s": "无法识别的参数：%s", "expected one argument": "需要一个参数值",
    "argument %(argument_name)s: %(message)s": "参数 %(argument_name)s：%(message)s",
    "not allowed with argument %s": "不能与参数 %s 同时使用", "invalid %(type)s value: %(value)r": "无效的 %(type)s 值：%(value)r",
}


def _localize_argparse():
    if tui.LANG == "zh":
        argparse._ = lambda s: _ARGPARSE_ZH.get(s, s)


def _add_model_args(q):
    """Options shared by `polish` and `preview`: how to run the model, how to cut long documents, retries."""
    q.add_argument("--backend", choices=["auto", "transformers", "llamacpp"],
                   help=t("运行方式；默认使用 humantalk install 保存的设置，否则自动选择（GPU 空闲显存 ≥ 28 GB 时用 transformers，否则用 llama.cpp）",
                          "default: what `humantalk install` saved, else auto (transformers with >=28 GB of free "
                          "GPU memory, otherwise llama.cpp)"))
    q.add_argument("--repo", help=t(f"Hugging Face 模型仓库，或包含模型文件的本地目录（默认：已保存的设置，否则 {REPO}）",
                                    f"Hugging Face model repository, or a local directory with the release files "
                                    f"(default: saved setting, else {REPO})"))
    q.add_argument("--quant", help=t(f"llama.cpp 使用的 GGUF：Q4_K_M、Q6_K、Q8_0 或 bf16（默认：已保存的设置，否则 {DEFAULT_QUANT}）",
                                     f"GGUF used by llama.cpp: Q4_K_M, Q6_K, Q8_0 or bf16 (default: saved setting, else {DEFAULT_QUANT})"))
    q.add_argument("--gguf", help=t("使用本地 GGUF 文件", "use a local GGUF file instead of downloading one"))
    q.add_argument("--llama-server", help=t("llama-server 可执行文件的路径", "path to the llama-server executable"))
    q.add_argument("--server-url", help=t("使用已运行的 OpenAI 兼容服务，例如 http://127.0.0.1:8000/v1",
                                          "use an OpenAI-compatible server you already run, e.g. http://127.0.0.1:8000/v1"))
    q.add_argument("--model", help=t("发送给 --server-url 的模型名（默认 humantalk）", "model name sent to --server-url (default humantalk)"))
    q.add_argument("--max-chars", type=int, default=6000,
                   help=t("超过此长度的文稿在段落处切分后逐段润色（默认 6000，约为最长的训练样本）",
                          "documents longer than this are split at paragraph breaks and polished piece by piece "
                          "(default 6000, about the longest training sample)"))
    q.add_argument("--no-retry", action="store_true",
                   help=t("不重写不合格的段落（为空、被截断、含模板标记，或长度比超出 0.5–2.0）",
                          "do not retry a bad chunk (empty, truncated, template markers, or length ratio outside 0.5-2.0)"))


def build_parser():
    _localize_argparse()
    p = argparse.ArgumentParser(prog="humantalk", description=t("HumanTalk：在本机运行的中文润色模型",
                                                                "HumanTalk: run the Chinese polishing model locally"))
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True, title=t("命令", "commands"), metavar=t("<命令>", "<command>"))

    q = sub.add_parser("polish", help=t("润色文件或标准输入；在终端中不带参数运行时打开浏览器界面",
                                        "polish a file or standard input; typed alone in a terminal, opens the browser page"))
    q.add_argument("input", nargs="?", help=t("输入文件（UTF-8）；为 - 或有管道输入时读取标准输入；在终端中省略时打开浏览器界面",
                                              "input file (UTF-8); '-' or piped input reads standard input; "
                                              "omitted in a terminal, the browser page opens"))
    q.add_argument("-o", "--output", help=t("输出文件；省略时输出到标准输出", "output file; write to standard output when omitted"))
    _add_model_args(q)
    q.add_argument("--no-split", action="store_true", help=t("不切分，整篇一次润色", "polish the whole document in one piece, however long"))
    q.add_argument("--json", action="store_true",
                   help=t("输出 JSON 统计（各段状态；未指定 -o 时还包含润色结果）",
                          "print a JSON report (per-chunk stats; plus the polished text when -o is not given)"))
    q.add_argument("-q", "--quiet", action="store_true", help=t("不显示进度", "do not print progress"))
    _add_browser_args(q)
    q.add_argument("--browser", action="store_true", help=argparse.SUPPRESS)  # what the old `humantalk preview` maps to
    q.set_defaults(func=cmd_polish)

    s = sub.add_parser("serve", help=t("本地常驻服务：在终端中直接运行时进入服务控制台",
                                       "the resident local service; in a terminal, opens the service console"))
    s.add_argument("--engine", choices=["vllm", "llamacpp"],
                   help=t("引擎；默认使用 humantalk install 保存的设置", "default: what `humantalk install` saved, else vLLM when a GPU has ~30 GB free, else llama-server"))
    s.add_argument("--repo", help=t(f"Hugging Face 模型仓库或本地目录（默认 {REPO}）", f"Hugging Face model repository or a local directory (default {REPO})"))
    s.add_argument("--quant", help=t(f"llama-server 使用的 GGUF：Q4_K_M、Q6_K、Q8_0 或 bf16（默认 {DEFAULT_QUANT}）",
                                     f"GGUF for llama-server: Q4_K_M, Q6_K, Q8_0 or bf16 (default {DEFAULT_QUANT})"))
    s.add_argument("--llama-server", help=t("llama-server 可执行文件的路径", "path to the llama-server executable"))
    s.add_argument("--vllm", help=t("vllm 可执行文件的路径（默认：humantalk install 安装的版本）",
                                    "path to the vllm executable to use (default: the one `humantalk install` set up)"))
    s.add_argument("--gpu", help=t("vLLM 使用的 GPU 编号（默认：空闲显存最多的一张）", "vLLM: index of the GPU to use (default: the one with the most free memory)"))
    s.add_argument("--host", help=t("监听地址（默认 127.0.0.1，仅本机可访问）", "address to listen on (default 127.0.0.1: only this computer)"))
    s.add_argument("--port", type=int, help=t("端口（vLLM 默认 8000，llama-server 默认 8080；被占用时顺延）",
                                              "port (default 8000 for vLLM, 8080 for llama-server, or the next free one)"))
    s.add_argument("--foreground", action="store_true", help=t("前台运行，按 Ctrl+C 停止服务", "stay attached; Ctrl+C stops the service"))
    g = s.add_mutually_exclusive_group()
    g.add_argument("--start", action="store_true", help=t("直接启动服务（适合脚本和智能体）", "start the service without the console (for scripts and agents)"))
    g.add_argument("--status", action="store_true", help=t("查看服务状态", "show whether the service is running"))
    g.add_argument("--stop", action="store_true", help=t("停止服务", "stop the service"))
    g.add_argument("--restart", action="store_true", help=t("重启服务", "stop the service, then start it again"))
    s.set_defaults(func=cmd_serve)

    d = sub.add_parser("doctor", help=t("查看本机可用的运行方式和已保存的设置", "show which inference backends this machine can use"))
    d.set_defaults(func=cmd_doctor)

    i = sub.add_parser("install", help=t("安装向导：检测设备、安装依赖、下载模型、自检，并可接入智能体",
                                         "setup wizard: scan this machine, install what it needs, optionally add the Skill"))
    i.add_argument("--backend", choices=["transformers", "llamacpp", "service", "ollama", "server"],
                   help=t("跳过提问，直接使用该运行方式（service：部署常驻的 vLLM / llama-server 本地服务）",
                          "skip the question and use this way of running the model "
                          "(service: deploy a local vLLM / llama-server service that stays loaded)"))
    i.add_argument("--engine", choices=["vllm", "llamacpp"], help=t("与 --backend service 同用：服务引擎", "with --backend service: which engine to deploy"))
    i.add_argument("--vllm", help=t("与 --backend service 同用：使用这个 vllm 可执行文件，不另行安装",
                                    "with --backend service: use this vllm executable instead of installing one"))
    i.add_argument("--quant", help=t("llama.cpp / Ollama 使用的 GGUF：Q4_K_M、Q6_K、Q8_0 或 bf16", "GGUF for llama.cpp / Ollama: Q4_K_M, Q6_K, Q8_0 or bf16"))
    i.add_argument("--server-url", help=t("与 --backend server 同用：OpenAI 兼容服务的地址", "with --backend server: the OpenAI-compatible endpoint"))
    i.add_argument("--model", help=t("与 --backend server 同用：模型名（默认 humantalk）", "with --backend server: the model name (default humantalk)"))
    i.add_argument("--lang", choices=["zh", "en"],
                   help=t("界面语言，之后所有命令都使用该语言；默认询问", "language of the wizard and, afterwards, of every command; default: ask"))
    i.add_argument("--skill", nargs="?", const="auto", choices=["auto", "claude", "codex", "all"],
                   help=t("仅安装 HumanTalk Skill，不运行安装向导；可指定 claude、codex 或 all（默认 auto：安装到已存在的 ~/.claude、~/.codex）",
                          "only install the HumanTalk Skill, without the wizard; claude, codex or all "
                          "(default auto: wherever ~/.claude or ~/.codex exists)"))
    i.add_argument("--skill-dir", help=t("与 --skill 同用：安装到此 Skill 目录（Skill 位于 <目录>/humantalk）",
                                         "with --skill: install into this skills directory (the Skill goes to <dir>/humantalk)"))
    i.add_argument("--force", action="store_true", help=t("与 --skill 同用：覆盖已存在且不是 HumanTalk Skill 的目录",
                                                          "with --skill: overwrite a directory that is not the HumanTalk Skill"))
    i.add_argument("--uninstall", action="store_true", help=t("与 --skill 同用：卸载 HumanTalk Skill",
                                                              "with --skill: remove the HumanTalk Skill"))
    i.add_argument("--agent", choices=["auto", "claude", "codex", "all", "none"],
                   help=t("安装向导第 6 步：不询问，直接决定是否接入 Claude Code / Codex（none：不接入）",
                          "wizard step 6 without asking: add the Skill to Claude Code / Codex (none: do not)"))
    i.add_argument("--source", choices=["hf", "mirror", "local"],
                   help=t("模型来源：hf（huggingface.co）、mirror（hf-mirror.com）或 local（已下载，配合 --model-path）；默认询问并推荐更快的来源",
                          "where the model files come from: hf (huggingface.co), mirror (hf-mirror.com), or local "
                          "(already downloaded; give --model-path). Default: ask, recommending the faster source"))
    i.add_argument("--pypi", choices=["official", "tuna", "aliyun", "tencent", "huawei"],
                   help=t("pip / uv 使用的 Python 软件源：official（pypi.org），或中国大陆镜像 tuna（清华）、aliyun、tencent、huawei；默认询问",
                          "Python package index for pip / uv installs: official (pypi.org), or a mirror that is usually "
                          "faster from mainland China: tuna (Tsinghua), aliyun, tencent, huawei. Default: ask"))
    i.add_argument("--model-path", help=t("使用本机已有的模型文件：目录或 .gguf 文件", "use model files already on this computer: a directory, or a .gguf file"))
    i.add_argument("--model-dir", help=t("模型下载目录（默认 ~/.cache/humantalk/models/HumanTalk），会写入设置",
                                         "download the model files into this directory "
                                         "(default ~/.cache/humantalk/models/HumanTalk); it is saved in the settings"))
    i.add_argument("--no-test", action="store_true", help=t("跳过自检", "skip the self-test"))
    i.add_argument("--repo", help=argparse.SUPPRESS)
    i.add_argument("-y", "--yes", action="store_true",
                   help=t("所有问题采用推荐答案（适合智能体和脚本）", "accept the recommended answer to every question (for agents and scripts)"))
    i.add_argument("--dry-run", action="store_true", help=t("只演示将执行的操作，不做任何改动", "show what would be done; change nothing"))
    i.set_defaults(func=cmd_install)

    return p


def _old_names(args: list[str]) -> list[str]:
    """Earlier command names keep working without being listed: `preview` is `polish --browser`, and
    `install-skill [--target T] [--dir D]` is `install --skill T [--skill-dir D]`."""
    if args[:1] == ["preview"]:
        return ["polish", "--browser", *args[1:]]
    if args[:1] == ["install-skill"]:
        out, rest, target = ["install"], args[1:], "auto"
        i = 0
        while i < len(rest):
            arg = rest[i]
            if arg in ("--target", "--dir") and i + 1 < len(rest):
                if arg == "--target":
                    target = rest[i + 1]
                else:
                    out += ["--skill-dir", rest[i + 1]]
                i += 2
                continue
            if arg.startswith("--target="):
                target = arg.split("=", 1)[1]
            elif arg.startswith("--dir="):
                out += ["--skill-dir", arg.split("=", 1)[1]]
            else:
                out.append(arg)
            i += 1
        return out + ["--skill", target]
    return args


def main(argv=None):
    tui.set_lang(config.load().get("lang") or tui.detect_lang())  # chosen in `humantalk install`
    args = sys.argv[1:] if argv is None else argv
    if not args or args in (["-h"], ["--help"]):
        try:
            print_home()
        except BrokenPipeError:  # e.g. `humantalk | head`
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return
    a = build_parser().parse_args(_old_names(list(args)))
    try:
        a.func(a)
    except (GenerationError, RuntimeError, OSError) as e:
        fail(str(e))
    except KeyboardInterrupt:
        print()
        sys.exit(130)


if __name__ == "__main__":
    main()
