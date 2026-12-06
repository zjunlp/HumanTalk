"""Command line: ``humantalk polish draft.md -o polished.md``."""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from . import __version__, config
from .backends import (DEFAULT_QUANT, REPO, GenerationError, LlamaCppBackend, ServerBackend,
                       TransformersBackend, auto_backend, cuda_free_memory_gb, find_llama_server)
from .core import Polisher


def backend_from_config(cfg: dict, repo: str = REPO, backend=None, quant=None, gguf=None, server_bin=None,
                        server_url=None, model=None):
    """Explicit arguments win; otherwise use what `humantalk install` saved; otherwise pick automatically."""
    if server_url:
        return ServerBackend(server_url, model=model or "humantalk")
    backend = backend or ("llamacpp" if gguf else None) or cfg.get("backend") or "auto"
    if backend == "server":
        if not cfg.get("server_url"):
            raise RuntimeError("the saved settings say 'server' but have no server_url; rerun humantalk install")
        return ServerBackend(cfg["server_url"], model=model or cfg.get("model") or "humantalk")
    kw = dict(repo=repo, quant=quant or cfg.get("quant") or DEFAULT_QUANT, gguf=gguf,
              server_bin=server_bin or cfg.get("llama_server"))
    if backend == "transformers":
        return TransformersBackend(repo=repo)
    if backend == "llamacpp":
        return LlamaCppBackend(**kw)
    return auto_backend(**kw)


def _backend(a):
    return backend_from_config(config.load(), repo=a.repo, backend=a.backend, quant=a.quant, gguf=a.gguf,
                               server_bin=a.llama_server, server_url=a.server_url, model=a.model)


def cmd_polish(a):
    text = sys.stdin.read() if a.input in (None, "-") else Path(a.input).read_text(encoding="utf-8")
    if not text.strip():
        sys.exit("[humantalk] error: the input is empty")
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
        print(f"[humantalk] warning: {summary['kept_original']} chunk(s) kept their original text; see --json for details",
              file=sys.stderr)


def cmd_doctor(a):
    print(f"humantalk {__version__}")
    print(f"Python {sys.version.split()[0]}")
    try:
        import torch
        import transformers
        print(f"torch {torch.__version__}, transformers {transformers.__version__}")
    except ImportError:
        print("torch / transformers: not installed (transformers backend unavailable)")
    gb = cuda_free_memory_gb()
    print(f"free NVIDIA GPU memory: {gb:.1f} GB" + (" (enough for the transformers backend)" if gb >= 28 else ""))
    print(f"llama-server: {find_llama_server() or 'not found'}")
    cfg = config.load()
    print(f"saved settings ({config.config_path()}): {json.dumps(cfg, ensure_ascii=False) if cfg else 'none; run humantalk install'}")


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
    return [homes[t] / "skills" / SKILL_NAME for t in targets]


def install_skill(targets, directory=None, force=False):
    """Copy the packaged Skill into each target; returns the directories written."""
    from importlib.resources import files
    src = files("humantalk") / "skill"
    written = []
    for d in _skill_dests(targets, directory):
        # Re-running updates our own Skill in place; anything else at that path is left alone unless force.
        if d.exists() and not _is_our_skill(d) and not force:
            raise RuntimeError(f"{d} exists and is not the HumanTalk Skill; pass --force to overwrite it")
        d.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and f.name.endswith(".md"):
                (d / f.name).write_bytes(f.read_bytes())
        written.append(d)
    return written


def cmd_install_skill(a):
    homes = _agent_homes()
    if a.target == "auto" and not a.dir:
        targets = [t for t, h in homes.items() if h.is_dir()]
        if not targets:
            sys.exit(f"[humantalk] error: found neither {homes['claude']} nor {homes['codex']}; "
                     "pass --target claude, --target codex, or --dir <skills directory>")
    else:
        targets = list(homes) if a.target in ("all", "auto") else [a.target]
    if a.uninstall:
        for d in _skill_dests(targets, a.dir):
            if _is_our_skill(d):
                shutil.rmtree(d)
                print(f"removed {d}")
            else:
                print(f"nothing to remove at {d}")
        return
    for d in install_skill(targets, a.dir, a.force):
        print(f"installed {d}")
    print("Restart Claude Code / Codex, then ask it to polish Chinese text (e.g. 帮我润色这段).")


def cmd_install(a):
    from .installer import run
    run(a)


def main(argv=None):
    p = argparse.ArgumentParser(prog="humantalk", description="HumanTalk: run the Chinese polishing model locally")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("polish", help="polish a file (or standard input)")
    q.add_argument("input", nargs="?", help="input file (UTF-8); read standard input when omitted or '-'")
    q.add_argument("-o", "--output", help="output file; write to standard output when omitted")
    q.add_argument("--backend", choices=["auto", "transformers", "llamacpp"],
                   help="default: what `humantalk install` saved, else auto (transformers with >=28 GB of free "
                        "GPU memory, otherwise llama.cpp)")
    q.add_argument("--repo", default=REPO, help=f"Hugging Face model repository (default {REPO})")
    q.add_argument("--quant", help=f"GGUF used by llama.cpp: Q4_K_M, Q6_K, Q8_0 or bf16 (default: saved setting, else {DEFAULT_QUANT})")
    q.add_argument("--gguf", help="use a local GGUF file instead of downloading one")
    q.add_argument("--llama-server", help="path to the llama-server executable")
    q.add_argument("--server-url", help="use an OpenAI-compatible server you already run, e.g. http://127.0.0.1:8000/v1")
    q.add_argument("--model", help="model name sent to --server-url (default humantalk)")
    q.add_argument("--max-chars", type=int, default=6000,
                   help="documents longer than this are split at paragraph breaks and polished piece by piece "
                        "(default 6000, about the longest training sample)")
    q.add_argument("--no-split", action="store_true", help="polish the whole document in one piece, however long")
    q.add_argument("--no-retry", action="store_true",
                   help="do not retry a bad chunk (empty, truncated, template markers, or length ratio outside 0.5-2.0)")
    q.add_argument("--json", action="store_true",
                   help="print a JSON report (per-chunk stats; plus the polished text when -o is not given)")
    q.add_argument("-q", "--quiet", action="store_true", help="do not print progress")
    q.set_defaults(func=cmd_polish)

    d = sub.add_parser("doctor", help="show which inference backends this machine can use")
    d.set_defaults(func=cmd_doctor)

    i = sub.add_parser("install", help="setup wizard: scan this machine, install what it needs, optionally add the Skill")
    i.add_argument("--backend", choices=["transformers", "llamacpp", "ollama", "server"],
                   help="skip the question and use this way of running the model")
    i.add_argument("--quant", help="GGUF for llama.cpp / Ollama: Q4_K_M, Q6_K, Q8_0 or bf16")
    i.add_argument("--server-url", help="with --backend server: the OpenAI-compatible endpoint")
    i.add_argument("--model", help="with --backend server: the model name (default humantalk)")
    i.add_argument("--skill", choices=["auto", "claude", "codex", "all", "none"],
                   help="install the Claude Code / Codex Skill without asking (auto: wherever ~/.claude or ~/.codex exists)")
    i.add_argument("--no-test", action="store_true", help="skip the self-test (which downloads the model)")
    i.add_argument("--repo", default=REPO, help=argparse.SUPPRESS)
    i.add_argument("-y", "--yes", action="store_true",
                   help="accept the recommended answer to every question (for agents and scripts)")
    i.add_argument("--dry-run", action="store_true", help="show what would be done; change nothing")
    i.set_defaults(func=cmd_install)

    k = sub.add_parser("install-skill", help="install the HumanTalk Skill for Claude Code and/or Codex")
    k.add_argument("--target", choices=["auto", "claude", "codex", "all"], default="auto",
                   help="auto (default): every agent whose config directory exists (~/.claude, ~/.codex)")
    k.add_argument("--dir", help="install into this skills directory instead (the Skill goes to <dir>/humantalk)")
    k.add_argument("--force", action="store_true", help="overwrite an existing directory that is not the HumanTalk Skill")
    k.add_argument("--uninstall", action="store_true", help="remove the HumanTalk Skill instead")
    k.set_defaults(func=cmd_install_skill)

    a = p.parse_args(argv)
    try:
        a.func(a)
    except (GenerationError, RuntimeError) as e:
        sys.exit(f"[humantalk] error: {e}")


if __name__ == "__main__":
    main()
