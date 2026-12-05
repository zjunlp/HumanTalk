"""Stage an optional GPU Space from the verified model package; never publish."""
import argparse
import json
from pathlib import Path
import shutil

from build_showcase import ROOT, build


def prepare(package, output):
    manifest = json.loads((package / "model_manifest.json").read_text(encoding="utf-8"))
    trusted = json.loads((ROOT / "assets/model_manifest.json").read_text(encoding="utf-8"))
    if (manifest["selected_checkpoint"] != 1704 or manifest["model_version"] != trusted["model_version"]
            or manifest["base_model"] != trusted["base_model"] or manifest["runtime_assets"] != trusted["runtime_assets"]):
        raise ValueError("基模、提示词或 checkpoint 不匹配")
    files = {item["name"]: item for item in manifest["adapter"]["files"]}
    original = {item["name"]: item for item in trusted["adapter"]["files"]}
    if set(files) != set(original) or files["adapter_model.safetensors"] != original["adapter_model.safetensors"] or files["adapter_config.json"]["sha256"] != "2bee3548ad11c0820cce10f0b4d535dd7406e694820b6c1532598e678d648b84":
        raise ValueError("不是已核验的 1704 公开配置和权重")
    output.mkdir(parents=True, exist_ok=False)
    for name in ("Dockerfile", "app.py", "README.md"):
        shutil.copyfile(ROOT / "showcase/live" / name, output / name)
    for name in ("model_manifest.json", "system.txt", "chat_template.jinja"):
        shutil.copyfile(package / name, output / name)
    shutil.copyfile(ROOT / "runtime/humantalk_local.py", output / "humantalk_local.py")
    shutil.copyfile(ROOT / "requirements.txt", output / "requirements.txt")
    (output / "index.html").write_text(build(live=True), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成候选 GPU Space，不上传、不启动模型")
    parser.add_argument("--model-package", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    prepare(args.model_package, args.output)
    print(args.output)
