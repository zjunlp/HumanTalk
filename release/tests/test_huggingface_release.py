import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPECIFICATION = importlib.util.spec_from_file_location("prepare_huggingface", ROOT / "tools/prepare_huggingface.py")
publisher = importlib.util.module_from_spec(SPECIFICATION)
SPECIFICATION.loader.exec_module(publisher)


class HuggingFaceReleaseTests(unittest.TestCase):
    def fixture(self, root):
        adapter = root / "weights/gemma-4-12b_lora_sft_v001/checkpoint-1704"
        adapter.mkdir(parents=True)
        (adapter / "adapter_model.safetensors").write_bytes(b"test-only-adapter")
        (adapter / "adapter_config.json").write_text(json.dumps({
            "base_model_name_or_path": "/internal/base", "revision": None, "r": 16}))
        assets = root / "assets"
        assets.mkdir()
        for name in ("system.txt", "chat_template.jinja"):
            (assets / name).write_text("test-only-prompt")
        manifest = {"selected_checkpoint": 1704, "model_version": "gemma-4-12b_lora_sft_v001",
                    "base_model": {"repository": "google/gemma-4-12B-it", "revision": "a" * 40},
                    "adapter": {"repository": None, "files": []}, "runtime_assets": {}}
        for file in adapter.iterdir():
            manifest["adapter"]["files"].append({
                "name": file.name, "bytes": file.stat().st_size,
                "sha256": hashlib.sha256(file.read_bytes()).hexdigest()})
        for key, name in (("system_prompt", "system.txt"), ("chat_template", "chat_template.jinja")):
            manifest["runtime_assets"][key] = {"name": name, "sha256": publisher.file_digest(assets / name)}
        (assets / "model_manifest.json").write_text(json.dumps(manifest))
        (root / "release_config.json").write_bytes((ROOT / "release_config.json").read_bytes())
        for name in publisher.CARD_FILES:
            file = root / "huggingface" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"test-only card asset")
        for name in publisher.RUNTIME_FILES:
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes((ROOT / name).read_bytes())
        return adapter

    def test_release_sanitizes_config_without_changing_original_or_weights(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = self.fixture(root)
            original_config = (adapter / "adapter_config.json").read_bytes()
            output = root / "prepared"
            report = publisher.prepare(root, output)
            self.assertEqual(report["status"], "prepared_not_uploaded")
            self.assertIsNone(report["repository"])
            self.assertEqual(report["target_repository"], "WangHX2026/HumanTalk-preview")
            self.assertEqual({file.relative_to(output).as_posix() for file in output.rglob("*") if file.is_file()}, publisher.PUBLIC_FILES)
            self.assertEqual({entry["name"] for entry in report["files"]}, publisher.PUBLIC_FILES)
            config = json.loads((output / "adapter_config.json").read_text())
            self.assertEqual(config["base_model_name_or_path"], "google/gemma-4-12B-it")
            self.assertEqual(config["revision"], "a" * 40)
            self.assertEqual(config["r"], 16)
            self.assertEqual((adapter / "adapter_config.json").read_bytes(), original_config)
            self.assertEqual((output / "adapter_model.safetensors").read_bytes(),
                             (adapter / "adapter_model.safetensors").read_bytes())
            inference = json.loads((output / "inference_config.json").read_text())
            self.assertEqual(inference["model"], {"base_model": "base_model", "adapter": ".",
                                                  "chat_template": "chat_template.jinja", "system_prompt": "system.txt"})
            self.assertIsNone(inference["service"]["token"])
            for name in publisher.RUNTIME_FILES:
                self.assertEqual((output / name).read_bytes(), (ROOT / name).read_bytes())
            manifest = json.loads((output / "model_manifest.json").read_text())
            for entry in manifest["adapter"]["files"]:
                self.assertEqual(entry["sha256"], publisher.file_digest(output / entry["name"]))

    def test_corrupted_source_is_rejected_before_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = self.fixture(root)
            (adapter / "adapter_model.safetensors").write_bytes(b"x" * len(b"test-only-adapter"))
            with self.assertRaisesRegex(ValueError, "SHA-256 不匹配"):
                publisher.prepare(root, root / "prepared")
            self.assertFalse((root / "prepared").exists())

    def test_nonempty_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            output = root / "prepared"
            output.mkdir()
            (output / "private.txt").write_text("must-not-be-uploaded")
            with self.assertRaisesRegex(ValueError, "发布目录必须为空"):
                publisher.prepare(root, output)

    def test_another_checkpoint_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            file = root / "assets/model_manifest.json"
            manifest = json.loads(file.read_text())
            manifest["selected_checkpoint"] = 1616
            file.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "发布版本必须是"):
                publisher.prepare(root, root / "prepared")


if __name__ == "__main__":
    unittest.main()
