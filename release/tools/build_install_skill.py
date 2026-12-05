"""Build the GitHub installer ZIP, manifest and legacy Markdown artifact."""
import argparse
import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import textwrap
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]


def package_files(root):
    names = ["Install-Windows.cmd", "Install-macOS.command", "bootstrap-windows.ps1",
             "install.py", "requirements.txt", "release_config.json"]
    files = [root / name for name in names]
    for directory in ("runtime", "assets", "skills"):
        files.extend(file for file in (root / directory).rglob("*")
                     if file.is_file() and "__pycache__" not in file.parts
                     and file.name not in ("local_install.json", "install_source.json", ".DS_Store")
                     and file.suffix != ".pyc")
    return sorted(files)


def archive_program(root):
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for file in package_files(root):
            info = ZipInfo(file.relative_to(root).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = (0o100755 if file.suffix == ".command" else 0o100644) << 16
            archive.writestr(info, file.read_bytes())
    return stream.getvalue()


def source_label(source, revision):
    if not source:
        return "公开下载地址待接入；已有 checkpoint-1704 本地权重可通过校验复用"
    if re.fullmatch(r"[\w.-]+(?:/[\w.-]+)?", source) and not source.startswith("weights/"):
        address = "https://huggingface.co/" + source
        if revision:
            address += "/tree/" + revision
        return address
    return "发布配置指定的本地目录（复用已有权重）"


def build(root, output):
    config = json.loads((root / "release_config.json").read_text(encoding="utf-8"))
    payload = archive_program(root)
    digest = hashlib.sha256(payload).hexdigest()
    model = config["model"]
    verified_model = json.loads((root / "assets/model_manifest.json").read_text(encoding="utf-8"))
    sources = {
        "base_model": source_label(model.get("base_model") or verified_model["base_model"]["repository"],
                                   model.get("base_revision") or verified_model["base_model"]["revision"]),
        "adapter": source_label(model.get("adapter"), model.get("adapter_revision")),
    }
    description = (root / "skills/humantalk-install/SKILL.md").read_text(encoding="utf-8").rstrip()
    description = description.replace("](scripts/", "](../skills/humantalk-install/scripts/")
    description += "\n\n## 安装文件来源\n\n"
    description += "| 组件 | 获取方式 |\n| --- | --- |\n"
    description += "| 安装程序、推理程序和润色 Skill | 本文件末尾内嵌，自动解压到用户目录 |\n"
    description += "| uv 0.13.12 | https://github.com/astral-sh/uv/releases/tag/0.13.12 （安装入口核对 SHA-256） |\n"
    description += "| Python 3.12 | uv 从官方 python-build-standalone 发布获取 |\n"
    description += "| 推理依赖 | requirements.txt，由 uv 从 PyPI 和所需 PyTorch 官方索引安装 |\n"
    description += "| 基模或合并权重 | " + sources["base_model"] + " |\n"
    description += "| LoRA adapter | " + sources["adapter"] + " |\n"
    if config.get("checkpoint_status") == "user_selected_source_pending":
        description += "\n1704 已完成来源核实及本地下载，本文件支持校验复用本地权重。公开 adapter 下载地址仍待接入；没有本地权重时安装器会返回具体缺项。\n"
    description += "\n## 内嵌安装程序\n\n下列数据由安装命令读取，无需逐行理解。\n\n"
    description += "<!-- HUMANTALK_PACKAGE_SHA256 " + digest + " -->\n"
    description += "<!-- HUMANTALK_PACKAGE_BEGIN -->\n"
    description += textwrap.fill(base64.b64encode(payload).decode("ascii"), width=100) + "\n"
    description += "<!-- HUMANTALK_PACKAGE_END -->\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(description, encoding="utf-8")
    archive_output = output.with_suffix(".zip")
    archive_output.write_bytes(payload)
    manifest = {
        "selected_checkpoint": config["selected_checkpoint"], "status": config["checkpoint_status"],
        "skill_file": output.name, "package_sha256": digest,
        "skill_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "archive_file": archive_output.name,
        "install_skill": "release/skills/humantalk-install/SKILL.md",
        "sources": sources, "contains_model_weights": False,
        "files": [file.relative_to(root).as_posix() for file in package_files(root)]
    }
    output.with_suffix(".json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description="构建 GitHub 链接安装所需的 ZIP 与校验清单，保留旧分发文件")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/humantalk-install.md")
    args = parser.parse_args()
    manifest = build(ROOT, args.output)
    print(json.dumps({key: manifest[key] for key in ("install_skill", "archive_file", "selected_checkpoint", "status")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
