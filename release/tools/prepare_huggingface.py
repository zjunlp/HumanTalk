"""Prepare a verified, allowlisted HuggingFace adapter release without publishing."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[1]
CARD_FILES = ("README.md", "LICENSE-CODE", "inference.py", "media/cover.png", "media/proof.png", "studio/index.html")
RUNTIME_FILES = ("requirements.txt", "runtime/humantalk_local.py")
PUBLIC_FILES = {*CARD_FILES, *RUNTIME_FILES, "adapter_config.json", "adapter_model.safetensors",
                "system.txt", "chat_template.jinja", "model_manifest.json", "inference_config.json"}


def file_digest(file):
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(file, value):
    file.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare(root, output):
    manifest = json.loads((root / "assets/model_manifest.json").read_text(encoding="utf-8"))
    release = json.loads((root / "release_config.json").read_text(encoding="utf-8"))
    if manifest["selected_checkpoint"] != 1704 or manifest["model_version"] != "gemma-4-12b_lora_sft_v001":
        raise ValueError("发布版本必须是 gemma-4-12b_lora_sft_v001 / checkpoint-1704")
    adapter = root / "weights" / manifest["model_version"] / "checkpoint-1704"
    output = output.expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("发布目录必须为空，避免意外上传旧文件")
    if output == root.resolve() or output == adapter.resolve():
        raise ValueError("发布目录不能覆盖源目录")
    sources = []
    for entry in manifest["adapter"]["files"]:
        if entry["name"] not in ("adapter_model.safetensors", "adapter_config.json"):
            raise ValueError("adapter 清单包含未批准的发布文件")
        sources.append((adapter / entry["name"], entry))
    for entry in manifest["runtime_assets"].values():
        if entry["name"] not in ("system.txt", "chat_template.jinja"):
            raise ValueError("提示词清单包含未批准的发布文件")
        sources.append((root / "assets" / entry["name"], entry))
    for source, entry in sources:
        if not source.is_file() or ("bytes" in entry and source.stat().st_size != entry["bytes"]):
            raise ValueError("源文件缺失或大小不匹配 " + source.name)
        if file_digest(source) != entry["sha256"]:
            raise ValueError("源文件 SHA-256 不匹配 " + source.name)
    config = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    config["base_model_name_or_path"] = manifest["base_model"]["repository"]
    config["revision"] = manifest["base_model"]["revision"]
    output.mkdir(parents=True, exist_ok=True)
    for source, entry in sources:
        if entry["name"] != "adapter_config.json":
            shutil.copyfile(source, output / entry["name"])
    write_json(output / "adapter_config.json", config)
    for source_root, names in ((root / "huggingface", CARD_FILES), (root, RUNTIME_FILES)):
        for name in names:
            destination = output / name
            destination.parent.mkdir(exist_ok=True)
            shutil.copyfile(source_root / name, destination)
    write_json(output / "inference_config.json", {
        "schema_version": release["schema_version"],
        "model": {"base_model": "base_model", "adapter": ".", "chat_template": "chat_template.jinja",
                  "system_prompt": "system.txt"},
        "runtime": release["runtime"],
        "service": {"host": "127.0.0.1", "port": release["service"]["port"], "token": None},
    })
    published = deepcopy(manifest)
    published["adapter"]["files"] = [
        {"name": name, "bytes": (output / name).stat().st_size, "sha256": file_digest(output / name)}
        for name in ("adapter_model.safetensors", "adapter_config.json")]
    published["notes"] = (
        "checkpoint-1704 adapter weights are unchanged. The published adapter config uses the official "
        "base repository and fixed revision instead of a training-server path. Repository hosting and "
        "the final adapter license remain pending until publication is authorized and verified.")
    write_json(output / "model_manifest.json", published)
    files = sorted(file for file in output.rglob("*") if file.is_file())
    if {file.relative_to(output).as_posix() for file in files} != PUBLIC_FILES:
        raise ValueError("发布目录文件与允许清单不一致")
    return {"status": "prepared_not_uploaded", "selected_checkpoint": 1704,
            "license_status": "pending_owner_decision", "repository": None,
            "target_repository": release["publication"]["huggingface_repository"],
            "files": [{"name": file.relative_to(output).as_posix(), "bytes": file.stat().st_size, "sha256": file_digest(file)}
                      for file in files]}


def main():
    parser = argparse.ArgumentParser(description="校验并准备 checkpoint-1704 的 HuggingFace 发布文件，不执行上传")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = prepare(ROOT, args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
