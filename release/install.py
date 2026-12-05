"""Install an isolated runtime and register the local HumanTalk skill."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parent
SKILL_NAMES = ("humantalk-install", "humantalk")


def installation_blocker(config):
    if config.get("checkpoint_status") == "user_selected_source_pending":
        checkpoint = config["selected_checkpoint"]
        return f"checkpoint-{checkpoint} 的公开权重下载地址尚未接入。已有本地权重时，请同时指定 --base-model、--adapter 和 --verify-local-model，校验通过后才能安装。"
    if not config["model"].get("base_model"):
        return "发布模型尚未选定，请填写 release_config.json 的 base_model，或传入 --base-model"
    return None


def verify_local_model(config, config_file):
    manifest = json.loads((ROOT / "assets/model_manifest.json").read_text(encoding="utf-8"))
    if manifest["selected_checkpoint"] != config["selected_checkpoint"]:
        raise ValueError("本地权重清单与选定 checkpoint 不一致")
    verified = deepcopy(config)
    model = verified["model"]
    for key in ("base_model", "adapter"):
        source = model_source(model.get(key), config_file)
        folder = Path(source)
        if not folder.is_dir():
            raise ValueError("本地校验模式需要已有的基模和 adapter 目录，不接受远端仓库 ID")
        validate_model_files(source, key)
        for entry in manifest[key]["files"]:
            file = folder / entry["name"]
            if not file.is_file() or file.stat().st_size != entry["bytes"]:
                raise ValueError("本地模型文件缺失或大小不匹配 " + str(file))
            print("正在校验 " + key + "/" + entry["name"], file=sys.stderr, flush=True)
            digest = hashlib.sha256()
            with file.open("rb") as stream:
                for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != entry["sha256"]:
                raise ValueError("本地模型 SHA-256 不匹配 " + str(file))
        model[key] = str(folder.resolve())
    for key, entry in manifest["runtime_assets"].items():
        file = ROOT / "assets" / entry["name"]
        if hashlib.sha256(file.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("训练提示词或模板 SHA-256 不匹配 " + str(file))
        model[key] = str(file.resolve())
    model["base_revision"] = manifest["base_model"]["revision"]
    model["adapter_revision"] = None
    verified["example_version"] = manifest["model_version"]
    verified["checkpoint_status"] = "user_selected_local_source_verified"
    verified["model_verification"] = {
        "method": "sha256_manifest", "selected_checkpoint": manifest["selected_checkpoint"],
        "model_version": manifest["model_version"],
        "manifest_sha256": hashlib.sha256((ROOT / "assets/model_manifest.json").read_bytes()).hexdigest()
    }
    return verified


def plan(config, target, frameworks):
    return {
        "target": str(target), "frameworks": frameworks,
        "skills": list(SKILL_NAMES), "selected_checkpoint": config.get("selected_checkpoint"),
        "installation_blocker": installation_blocker(config),
        "base_model": config["model"].get("base_model"),
        "adapter": config["model"].get("adapter"),
        "steps": ["create Python 3.12 environment", "install inference dependencies",
                  "resolve model artifacts", "copy runtime and prompts", "register skills", "write local configuration"],
        "publication_status": config["release_status"]
    }


def model_source(source, config_file):
    if not isinstance(source, str) or not source.strip():
        raise ValueError("模型来源为空，请配置本地目录或 HuggingFace 仓库 ID")
    local = Path(source).expanduser()
    if not local.is_absolute():
        local = config_file.parent / local
    if local.is_dir():
        return str(local.resolve())
    if source.startswith(("weights/", "./", "../", "~", "/")) or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)?", source):
        raise ValueError("本地模型目录不存在 " + str(local) + "；请提供完整权重目录或已发布的 HuggingFace 仓库 ID")
    return source


def validate_model_files(source, kind):
    folder = Path(source)
    if not folder.is_dir():
        return
    required = "adapter_config.json" if kind == "adapter" else "config.json"
    if not (folder / required).is_file():
        raise ValueError("模型目录缺少 " + str(folder / required))
    index = folder / "model.safetensors.index.json"
    if kind == "adapter":
        weights = [folder / "adapter_model.safetensors"]
    elif index.is_file():
        mapping = json.loads(index.read_text(encoding="utf-8")).get("weight_map", {})
        weights = [folder / name for name in set(mapping.values())]
    else:
        weights = [folder / "model.safetensors"]
    if not weights or any(not file.is_file() or file.stat().st_size == 0 for file in weights):
        raise ValueError("模型权重缺失或不完整 " + str(folder))


def resolve_model(source, revision, python, config_file):
    source = model_source(source, config_file)
    if Path(source).is_dir():
        return source
    script = (
        "from huggingface_hub import snapshot_download; import json,sys; "
        "print(json.dumps(snapshot_download(repo_id=sys.argv[1], revision=sys.argv[2] or None, "
        "allow_patterns=['*.safetensors','*.json','*.model','*.txt','*.jinja','*.tiktoken']),ensure_ascii=False))"
    )
    result = subprocess.run([str(python), "-c", script, source, revision or ""],
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise ValueError("模型下载失败 " + result.stderr[-2000:])
    return json.loads(result.stdout.strip().splitlines()[-1])


def stop_existing_service(target):
    installed = target / "config.json"
    if not installed.exists():
        return
    config = json.loads(installed.read_text(encoding="utf-8"))
    request = urllib.request.Request(
        "http://127.0.0.1:" + str(config["service"]["port"]) + "/shutdown",
        data=b"{}", headers={"X-HumanTalk-Key": config["service"]["token"], "Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=config["runtime"]["request_timeout_seconds"]) as response:
            response.read()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                health = urllib.request.Request(
                    "http://127.0.0.1:" + str(config["service"]["port"]) + "/health",
                    headers={"X-HumanTalk-Key": config["service"]["token"]}
                )
                with opener.open(health, timeout=1):
                    pass
            except urllib.error.HTTPError as error:
                raise ValueError("服务端口上的认证发生变化，更新已停止") from error
            except urllib.error.URLError as error:
                if isinstance(error.reason, ConnectionRefusedError):
                    return
            except TimeoutError:
                pass
            time.sleep(0.2)
        raise ValueError("已有服务仍未退出，请等待当前请求结束后重试")
    except urllib.error.HTTPError as error:
        raise ValueError("已有服务未接受更新请求，请检查本地运行配置") from error
    except urllib.error.URLError as error:
        if not isinstance(error.reason, ConnectionRefusedError):
            raise ValueError("无法确认已有服务已退出，请稍后重试") from error


def write_config(file, config):
    descriptor, temporary = tempfile.mkstemp(prefix=".config-", dir=file.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(config, stream, ensure_ascii=False, indent=2)
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        os.replace(temporary, file)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def skill_destination(framework, skill_name):
    folder = ".agents" if framework == "codex" else ".claude"
    return Path.home() / folder / "skills" / skill_name


def register_skill(framework, target, python, replace, transaction=None, *, skill_name="humantalk"):
    destination = skill_destination(framework, skill_name)
    if destination.exists() and not replace:
        raise ValueError("Skill 目录已存在，更新时请明确传入 --replace-skill " + str(destination))
    source = ROOT / "skills" / skill_name
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix=".humantalk-stage-", dir=destination.parent))
    backup = None
    try:
        shutil.copytree(source, staged, dirs_exist_ok=True)
        if skill_name == "humantalk":
            settings = {"python": str(python), "runtime": str(target / "runtime/humantalk_local.py"),
                        "config": str(target / "config.json")}
            (staged / "scripts/local_install.json").write_text(
                json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        elif skill_name == "humantalk-install":
            scripts = staged / "scripts"
            scripts.mkdir(exist_ok=True)
            (scripts / "install_source.json").write_text(
                json.dumps({"package_root": str(ROOT), "target": str(target)}, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
        if destination.exists():
            backup = destination.with_name(".humantalk-backup-" + secrets.token_hex(8))
            os.replace(destination, backup)
        try:
            os.replace(staged, destination)
        except OSError:
            if backup:
                os.replace(backup, destination)
            raise
        if transaction is not None:
            transaction.append((destination, backup))
        elif backup:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if staged.exists():
            shutil.rmtree(staged, ignore_errors=True)
    return str(destination)


def install(config, config_file, target, frameworks, uv, replace):
    blocker = installation_blocker(config)
    if blocker:
        raise ValueError(blocker)
    if sys.platform == "darwin" and platform.machine() != "arm64":
        raise ValueError("当前 PyTorch 2.11.0 没有 Intel Mac 安装包；macOS 安装目前支持 Apple Silicon")
    if sys.platform == "win32" and platform.machine().lower() not in ("amd64", "x86_64"):
        raise ValueError("当前 PyTorch 2.11.0 安装方案支持 Windows x64，Windows ARM 和 32 位系统待适配")
    registrations = []
    for framework in frameworks:
        for skill_name in SKILL_NAMES:
            destination = skill_destination(framework, skill_name)
            if destination.exists() and not replace:
                if skill_name == "humantalk-install" and (destination / "SKILL.md").is_file():
                    continue
                raise ValueError("Skill 目录已存在，更新时请明确传入 --replace-skill " + str(destination))
            registrations.append((framework, skill_name))
    if (target / "config.json").exists() and not replace:
        raise ValueError("本地安装已存在，更新时请明确传入 --replace-skill")
    runtime_config = deepcopy(config)
    model = runtime_config["model"]
    for key in ("base_model", "adapter"):
        if model.get(key):
            model[key] = model_source(model[key], config_file)
            validate_model_files(model[key], key)
    prompts = {}
    for key in ("chat_template", "system_prompt"):
        value = model.get(key)
        if value:
            source = Path(value).expanduser()
            if not source.is_absolute():
                source = config_file.parent / source
            prompts[key] = (source.name, source.read_bytes())
    target.mkdir(parents=True, exist_ok=True)
    lock = target / ".install.lock"
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise ValueError("已有安装正在进行；若上次被强制中断，请先检查 " + str(lock)) from error
    backup = Path(tempfile.mkdtemp(prefix=".install-backup-", dir=target))
    managed_names = ("venv", "runtime", "assets", "config.json")
    original_names = {name for name in managed_names if (target / name).exists()}
    moved = []
    transaction = []
    cleanup_backup = False
    try:
        stop_existing_service(target)
        for name in managed_names:
            existing = target / name
            if existing.exists():
                os.replace(existing, backup / name)
                moved.append(name)
        environment = target / "venv"
        subprocess.run([uv, "venv", "--python", "3.12", str(environment)], check=True)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run([uv, "pip", "install", "--python", str(python), "--torch-backend", "auto",
                        "-r", str(ROOT / "requirements.txt")], check=True)
        subprocess.run([str(python), "-c", "import torch, transformers, peft, accelerate, safetensors; print('HumanTalk dependencies ready')"], check=True)
        for key, revision in (("base_model", "base_revision"), ("adapter", "adapter_revision")):
            if model.get(key):
                model[key] = resolve_model(model[key], model.get(revision), python, config_file)
                validate_model_files(model[key], key)
        for directory in ("runtime", "assets"):
            shutil.copytree(ROOT / directory, target / directory)
        for key, (name, content) in prompts.items():
            destination = target / "assets" / name
            destination.write_bytes(content)
            model[key] = str(destination)
        runtime_config["runtime"]["python"] = str(python.absolute())
        runtime_config["service"]["token"] = secrets.token_urlsafe(32)
        destinations = [register_skill(framework, target, python, replace, transaction, skill_name=skill_name)
                        for framework, skill_name in registrations]
        write_config(target / "config.json", runtime_config)
        cleanup_backup = True
    except BaseException:
        for destination, skill_backup in reversed(transaction):
            shutil.rmtree(destination)
            if skill_backup:
                os.replace(skill_backup, destination)
        for name in managed_names:
            existing = target / name
            if name in moved or name not in original_names:
                if existing.is_dir():
                    shutil.rmtree(existing)
                elif existing.exists():
                    existing.unlink()
            if name in moved:
                os.replace(backup / name, existing)
        cleanup_backup = True
        raise
    finally:
        if cleanup_backup:
            shutil.rmtree(backup, ignore_errors=True)
        lock.rmdir()
    for destination, skill_backup in transaction:
        if skill_backup:
            shutil.rmtree(skill_backup, ignore_errors=True)
    print(json.dumps({"installed": str(target), "skills": destinations}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="HumanTalk 本地安装程序")
    parser.add_argument("--config", type=Path, default=ROOT / "release_config.json")
    parser.add_argument("--base-model")
    parser.add_argument("--base-revision")
    parser.add_argument("--adapter")
    parser.add_argument("--adapter-revision")
    parser.add_argument("--verify-local-model", action="store_true")
    parser.add_argument("--framework", choices=["both", "codex", "claude"], default="both")
    parser.add_argument("--target", type=Path, default=Path.home() / ".humantalk")
    parser.add_argument("--uv", default=os.environ.get("HUMANTALK_UV") or shutil.which("uv"))
    parser.add_argument("--replace-skill", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        config_file = args.config.expanduser().resolve()
        config = json.loads(config_file.read_text(encoding="utf-8"))
        if args.base_model:
            if args.base_model != config["model"].get("base_model"):
                config["model"]["base_revision"] = None
            config["model"]["base_model"] = args.base_model
        if args.adapter is not None:
            if args.adapter != config["model"].get("adapter"):
                config["model"]["adapter_revision"] = None
            config["model"]["adapter"] = args.adapter
        if args.base_revision:
            config["model"]["base_revision"] = args.base_revision
        if args.adapter_revision:
            config["model"]["adapter_revision"] = args.adapter_revision
        if args.verify_local_model:
            if not args.base_model or not args.adapter:
                raise ValueError("--verify-local-model 必须同时提供本地 --base-model 和 --adapter")
            config = verify_local_model(config, config_file)
        frameworks = ["codex", "claude"] if args.framework == "both" else [args.framework]
        if args.dry_run:
            print(json.dumps(plan(config, args.target, frameworks), ensure_ascii=False, indent=2))
            return 0
        if not args.uv:
            raise ValueError(installation_blocker(config) or "缺少 uv，请使用对应平台的安装入口")
        install(config, config_file, args.target.expanduser().resolve(), frameworks, args.uv, args.replace_skill)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print("HumanTalk 安装错误 " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
