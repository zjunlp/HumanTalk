import importlib.util
import base64
import hashlib
from io import BytesIO
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from zipfile import ZipFile
from unittest.mock import patch
import urllib.error
from io import BytesIO
from functools import partial
from http.server import HTTPServer


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, file):
    specification = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


runtime = load_module("humantalk_local", ROOT / "runtime/humantalk_local.py")
installer = load_module("humantalk_install", ROOT / "install.py")
skill = load_module("humantalk_skill", ROOT / "skills/humantalk/scripts/polish.py")
smoke = load_module("humantalk_real_smoke", ROOT / "tests/run_real_smoke.py")
builder = load_module("humantalk_skill_builder", ROOT / "tools/build_install_skill.py")


class LocalReleaseTests(unittest.TestCase):
    def config(self):
        return json.loads((ROOT / "release_config.json").read_text(encoding="utf-8"))

    def test_smoke_sources_pass_mechanical_self_checks(self):
        cases = json.loads((ROOT / "tests/fixtures/real_smoke_cases.json").read_text(encoding="utf-8"))
        for case in cases:
            with self.subTest(case=case["id"]):
                checks = smoke.check_output(case, case["source"])
                self.assertEqual(checks["missing_protected_literals"], [])
                self.assertEqual(checks["changed_or_missing_exact_heading_lines"], [])
                self.assertTrue(checks["heading_and_list_markers_unchanged"])
                self.assertTrue(checks["code_blocks_unchanged"])
                self.assertTrue(checks["requires_manual_semantic_review"])

    def test_forwarded_single_file_extracts_and_runs_installer_without_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            output = folder / "humantalk-install.md"
            manifest = builder.build(ROOT, output)
            content = output.read_text(encoding="utf-8")
            encoded = content.split("<!-- HUMANTALK_PACKAGE_BEGIN -->\n", 1)[1].split("<!-- HUMANTALK_PACKAGE_END -->", 1)[0]
            payload = base64.b64decode(encoded, validate=False)
            self.assertEqual(hashlib.sha256(payload).hexdigest(), manifest["package_sha256"])
            extracted = folder / "forwarded-source"
            with ZipFile(BytesIO(payload)) as archive:
                names = archive.namelist()
                self.assertNotIn("tests/test_local_release.py", names)
                self.assertIn("assets/model_manifest.json", names)
                self.assertTrue(all(not name.endswith(".safetensors") for name in names))
                archive.extractall(extracted)
            result = subprocess.run(
                [sys.executable, str(extracted / "install.py"), "--dry-run", "--framework", "claude"],
                cwd=folder, capture_output=True, text=True, check=True
            )
            plan = json.loads(result.stdout)
            self.assertEqual(plan["selected_checkpoint"], 1704)
            self.assertEqual(plan["frameworks"], ["claude"])
            self.assertEqual(plan["skills"], ["humantalk-install", "humantalk"])
            self.assertTrue((extracted / "skills/humantalk/scripts/polish.py").is_file())
            self.assertTrue((extracted / "skills/humantalk-install/SKILL.md").is_file())

    def test_smoke_logging_survives_closed_output_pipe(self):
        with patch("builtins.print", side_effect=BrokenPipeError):
            smoke.emit("validation progress")

    def test_github_zip_matches_manifest_and_contains_standard_skill(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "humantalk-install.md"
            manifest = builder.build(ROOT, output)
            archive_bytes = output.with_suffix(".zip").read_bytes()
            self.assertEqual(hashlib.sha256(archive_bytes).hexdigest(), manifest["package_sha256"])
            self.assertEqual(manifest["archive_file"], "humantalk-install.zip")
            with ZipFile(BytesIO(archive_bytes)) as archive:
                self.assertEqual(archive.read("skills/humantalk-install/SKILL.md"),
                                 (ROOT / "skills/humantalk-install/SKILL.md").read_bytes())
                self.assertIn("skills/humantalk-install/scripts/install-from-github.sh", archive.namelist())
                self.assertIn("skills/humantalk-install/scripts/install-from-github.ps1", archive.namelist())
                self.assertNotIn("dist/humantalk-install.zip", archive.namelist())

    def prepare_github_bootstrap_fixture(self, root, corrupt_hash=False):
        archive_stream = BytesIO()
        entrypoint = b'#!/bin/bash\nprintf "%s\\n" "$@" > "$HUMANTALK_TEST_INSTALLER_ARGS"\n'
        with ZipFile(archive_stream, "w") as archive:
            archive.writestr("Install-macOS.command", entrypoint)
        archive_bytes = archive_stream.getvalue()
        archive_path = root / "package.zip"
        archive_path.write_bytes(archive_bytes)
        manifest = {"archive_file": "humantalk-install.zip",
                    "package_sha256": "0" * 64 if corrupt_hash else hashlib.sha256(archive_bytes).hexdigest()}
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))
        binary = root / "bin"
        binary.mkdir()
        github = binary / "gh"
        github.write_text('#!/bin/bash\n'
                          'if [ "$1" = "auth" ]; then exit 0; fi\n'
                          'printf "%s\\n" "$2" >> "$HUMANTALK_TEST_REQUESTS"\n'
                          'case "$2" in\n'
                          '*humantalk-install.json*) base64 < "$HUMANTALK_TEST_MANIFEST" ;;\n'
                          '*humantalk-install.zip*) base64 < "$HUMANTALK_TEST_ARCHIVE" ;;\n'
                          '*) exit 3 ;;\n'
                          'esac\n')
        github.chmod(0o755)
        return dict(os.environ, HOME=str(root), PATH=str(binary) + os.pathsep + os.environ.get("PATH", ""),
                    HUMANTALK_TEST_MANIFEST=str(manifest_path), HUMANTALK_TEST_ARCHIVE=str(archive_path),
                    HUMANTALK_TEST_REQUESTS=str(root / "requests.txt"),
                    HUMANTALK_TEST_INSTALLER_ARGS=str(root / "installer_args.txt"))

    def test_legacy_artifact_helper_links_resolve_in_published_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "humantalk-install.md"
            builder.build(ROOT, output)
            links = re.findall(r"\]\(([^)]+)\)", output.read_text())
            local_links = [link for link in links if "://" not in link and not link.startswith("#")]
            self.assertTrue(local_links)
            for link in local_links:
                self.assertTrue((ROOT / "dist" / link).resolve().is_file(), link)

    @unittest.skipIf(os.name == "nt", "Bash bootstrap is a macOS entrypoint")
    def test_github_bootstrap_rejects_mutable_ref_before_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = self.prepare_github_bootstrap_fixture(root)
            result = subprocess.run(["bash", str(ROOT / "skills/humantalk-install/scripts/install-from-github.sh"),
                                     "--ref", "main"], env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse((root / "requests.txt").exists())
            self.assertFalse((root / "installer_args.txt").exists())

    @unittest.skipUnless(sys.platform == "darwin", "Requires native macOS base64 and plutil")
    def test_github_bootstrap_pins_downloads_and_forwards_installer_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = self.prepare_github_bootstrap_fixture(root)
            reference = "a" * 40
            result = subprocess.run(["bash", str(ROOT / "skills/humantalk-install/scripts/install-from-github.sh"),
                                     "--ref", reference, "--framework", "codex", "--dry-run"],
                                    env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "installer_args.txt").read_text().splitlines(),
                             ["--framework", "codex", "--dry-run"])
            requests = (root / "requests.txt").read_text().splitlines()
            self.assertEqual(len(requests), 2)
            self.assertEqual(requests, [
                "repos/zjunlp/HumanTalk/contents/release/dist/" + name + "?ref=" + reference
                for name in ("humantalk-install.json", "humantalk-install.zip")])

    @unittest.skipUnless(sys.platform == "darwin", "Requires native macOS base64 and plutil")
    def test_github_bootstrap_corrupt_package_does_not_run_installer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = self.prepare_github_bootstrap_fixture(root, corrupt_hash=True)
            result = subprocess.run(["bash", str(ROOT / "skills/humantalk-install/scripts/install-from-github.sh"),
                                     "--ref", "a" * 40, "--dry-run"],
                                    env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("SHA-256", result.stderr)
            self.assertFalse((root / "installer_args.txt").exists())
            self.assertFalse((root / ".humantalk-bootstrap").exists())

    def test_smoke_flags_changed_list_style_and_code(self):
        cases = json.loads((ROOT / "tests/fixtures/real_smoke_cases.json").read_text(encoding="utf-8"))
        case = next(case for case in cases if case["id"] == "readme")
        changed_list = case["source"].replace("- 将草稿保存", "1. 将草稿保存")
        self.assertFalse(smoke.check_output(case, changed_list)["heading_and_list_markers_unchanged"])
        changed_code = case["source"].replace("python demo.py", "python other.py")
        self.assertFalse(smoke.check_output(case, changed_code)["code_blocks_unchanged"])

    def test_selected_checkpoint_without_verified_source_cannot_install(self):
        config = self.config()
        self.assertEqual(config["selected_checkpoint"], 1704)
        if config["checkpoint_status"] != "user_selected_source_pending":
            self.assertIsNone(installer.installation_blocker(config))
            return
        self.assertIsNone(config["model"]["base_model"])
        self.assertIsNone(config["model"]["adapter"])
        config["model"]["base_model"] = "example/manual-override"
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "no-install"
            with patch.object(installer.subprocess, "run") as process:
                with self.assertRaisesRegex(ValueError, "checkpoint-1704"):
                    installer.install(config, ROOT / "release_config.json", target, ["codex"], "uv", False)
                process.assert_not_called()
            self.assertFalse(target.exists())

    def test_source_preserves_whitespace_and_markdown(self):
        source = "  # 标题\n\n```python\nvalue = 3\n```\n"
        self.assertEqual(runtime.validate_source(source), source)

    def test_source_rejects_empty_text(self):
        for source in [None, "", " \n", []]:
            with self.subTest(source=source), self.assertRaises(ValueError):
                runtime.validate_source(source)

    def test_answer_preserves_full_text(self):
        answer = "# 标题\n正文与数字 37。\n"
        self.assertEqual(runtime.validate_answer([42, 7], [7], answer, 2), answer)

    def test_answer_rejects_exhausted_budget(self):
        with self.assertRaisesRegex(ValueError, "token 上限"):
            runtime.validate_answer([1, 2], [7], "未完成正文", 2)

    def test_answer_rejects_missing_end_and_empty_body(self):
        for tokens, text in [([1], "正文"), ([7], ""), ([], "")]:
            with self.subTest(tokens=tokens), self.assertRaises(ValueError):
                runtime.validate_answer(tokens, [7], text, 5)

    def test_config_rejects_external_bind(self):
        config = self.config()
        config["service"]["host"] = "0.0.0.0"
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "config.json"
            file.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "127.0.0.1"):
                runtime.load_config(file)

    def test_config_rejects_zero_output_budget(self):
        config = self.config()
        config["runtime"]["max_new_tokens"] = 0
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "config.json"
            file.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "正数"):
                runtime.load_config(file)

    def test_model_path_resolves_against_config(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "config.json"
            self.assertEqual(runtime.local_path("assets/system.txt", file), (Path(directory) / "assets/system.txt").resolve())

    def test_atomic_write_preserves_previous_output_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "正文.md"
            file.write_text("原文", encoding="utf-8")
            with patch.object(runtime.os, "replace", side_effect=OSError("write failed")):
                with self.assertRaises(OSError):
                    runtime.write_output(file, "新正文")
            self.assertEqual(file.read_text(encoding="utf-8"), "原文")
            self.assertEqual(list(Path(directory).iterdir()), [file])

    def test_atomic_write_preserves_output_newlines(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "正文.md"
            runtime.write_output(file, "标题\r\n正文\n")
            self.assertEqual(file.read_bytes(), "标题\r\n正文\n".encode("utf-8"))

    def test_unconfigured_model_stops_before_launching(self):
        with patch.object(runtime.subprocess, "Popen") as process:
            with self.assertRaisesRegex(ValueError, "尚未配置"):
                runtime.ensure_server(self.config(), ROOT / "release_config.json")
            process.assert_not_called()

    def test_authenticated_service_errors_are_visible(self):
        error = urllib.error.HTTPError("http://127.0.0.1", 403, "Forbidden", {}, BytesIO(b'{"error":"wrong key"}'))
        with patch.object(runtime.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(runtime.ServiceError, "wrong key"):
                runtime.api_request(self.config(), "/health")

    def test_authentication_error_does_not_spawn_duplicate_server(self):
        config = self.config()
        config["model"]["base_model"] = "/example/model"
        config["service"]["token"] = "test-key"
        with patch.object(runtime, "api_request", side_effect=runtime.ServiceError("wrong key")):
            with patch.object(runtime.subprocess, "Popen") as process:
                with self.assertRaises(runtime.ServiceError):
                    runtime.ensure_server(config, ROOT / "release_config.json")
                process.assert_not_called()

    def test_install_plan_has_both_frameworks(self):
        config = self.config()
        result = installer.plan(config, Path("example"), ["codex", "claude"])
        self.assertEqual(result["frameworks"], ["codex", "claude"])
        self.assertEqual(result["base_model"], config["model"]["base_model"])
        self.assertEqual(result["adapter"], config["model"]["adapter"])
        self.assertCountEqual(result["skills"], ["humantalk-install", "humantalk"])

    def test_existing_local_model_avoids_download(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(installer.subprocess, "run") as process:
                result = installer.resolve_model(directory, None, Path("python"), ROOT / "release_config.json")
                self.assertEqual(result, str(Path(directory).resolve()))
                process.assert_not_called()

    def test_missing_local_weights_fail_before_environment_creation(self):
        config = self.config()
        config["checkpoint_status"] = "test_fixture"
        config["model"]["base_model"] = "weights/missing-base"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(installer.subprocess, "run") as process:
                with self.assertRaisesRegex(ValueError, "本地模型目录不存在"):
                    installer.install(config, root / "config.json", root / "install", [], "uv", False)
                process.assert_not_called()

    def test_huggingface_model_ids_remain_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            for source in ("gpt2", "google/gemma-4-12B-it"):
                with self.subTest(source=source):
                    self.assertEqual(installer.model_source(source, Path(directory) / "config.json"), source)

    def test_relative_model_uses_config_directory_even_when_cwd_has_same_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config/models/base").mkdir(parents=True)
            (root / "cwd/models/base").mkdir(parents=True)
            previous = Path.cwd()
            try:
                os.chdir(root / "cwd")
                result = installer.model_source("models/base", root / "config/release.json")
            finally:
                os.chdir(previous)
            self.assertEqual(result, str((root / "config/models/base").resolve()))

    def test_sharded_weights_require_all_referenced_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config.json").write_text("{}")
            (root / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {"layer": "part.safetensors"}}))
            with self.assertRaisesRegex(ValueError, "权重缺失"):
                installer.validate_model_files(str(root), "base_model")

    def prepare_install_config(self, root):
        config = self.config()
        config["checkpoint_status"] = "test_fixture"
        base = root / "base"
        base.mkdir()
        (base / "config.json").write_text("{}")
        (base / "model.safetensors").write_bytes(b"test-only-placeholder")
        config["model"].update(base_model=str(base), adapter=None,
                               system_prompt=str(ROOT / "assets/system.txt"),
                               chat_template=str(ROOT / "assets/chat_template.jinja"))
        return config

    def prepare_verified_local_config(self, root):
        config = self.prepare_install_config(root)
        config["checkpoint_status"] = "user_selected_source_pending"
        adapter = root / "adapter"
        adapter.mkdir()
        (adapter / "adapter_config.json").write_text("{}")
        (adapter / "adapter_model.safetensors").write_bytes(b"selected-test-adapter")
        config["model"]["adapter"] = str(adapter)
        assets = root / "assets"
        assets.mkdir()
        for name in ("system.txt", "chat_template.jinja"):
            (assets / name).write_bytes((ROOT / "assets" / name).read_bytes())
        manifest = {"model_version": "gemma-4-12b_lora_sft_v001", "selected_checkpoint": 1704,
                    "runtime_assets": {}}
        for key, folder in (("base_model", root / "base"), ("adapter", adapter)):
            manifest[key] = {"revision": "test-fixed-revision", "files": [
                {"name": file.name, "bytes": file.stat().st_size,
                 "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}
                for file in sorted(folder.iterdir())]}
        for key, name in (("system_prompt", "system.txt"), ("chat_template", "chat_template.jinja")):
            manifest["runtime_assets"][key] = {
                "name": name, "sha256": hashlib.sha256((assets / name).read_bytes()).hexdigest()}
        (assets / "model_manifest.json").write_text(json.dumps(manifest))
        return config

    def test_verified_local_model_clears_blocker_only_after_matching_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            config = self.prepare_verified_local_config(root)
            with patch.object(installer, "ROOT", root):
                verified = installer.verify_local_model(config, root / "release_config.json")
            self.assertIsNone(installer.installation_blocker(verified))
            self.assertEqual(verified["model_verification"]["selected_checkpoint"], 1704)
            self.assertEqual(verified["model"]["adapter"], str(root / "adapter"))
            self.assertEqual(verified["model"]["system_prompt"], str(root / "assets/system.txt"))
            self.assertEqual(config["checkpoint_status"], "user_selected_source_pending")

    def test_corrupted_local_adapter_does_not_clear_version_blocker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.prepare_verified_local_config(root)
            file = root / "adapter/adapter_model.safetensors"
            file.write_bytes(b"x" * file.stat().st_size)
            with patch.object(installer, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "SHA-256 不匹配"):
                    installer.verify_local_model(config, root / "release_config.json")
            self.assertEqual(config["checkpoint_status"], "user_selected_source_pending")

    def test_local_verification_rejects_another_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.prepare_verified_local_config(root)
            config["selected_checkpoint"] = 1616
            with patch.object(installer, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "checkpoint 不一致"):
                    installer.verify_local_model(config, root / "release_config.json")

    def test_local_verification_cli_requires_both_model_paths(self):
        arguments = ["install.py", "--verify-local-model", "--base-model", "example/base"]
        with patch.object(installer.sys, "argv", arguments):
            with patch.object(installer, "install") as execute:
                self.assertEqual(installer.main(), 2)
                execute.assert_not_called()

    @unittest.skipIf(os.name == "nt", "Unix venv symlink regression")
    def test_installed_interpreter_retains_virtual_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            config = self.prepare_install_config(root)
            target = root / "install"
            environment = target / "venv"
            existing_installer = root / ".agents/skills/humantalk-install/SKILL.md"
            existing_installer.parent.mkdir(parents=True)
            existing_installer.write_text("Bootstrap already in place", encoding="utf-8")
            real_run = subprocess.run

            def install_environment(command, **options):
                if command[1] == "venv":
                    real_run([sys.executable, "-m", "venv", "--without-pip", str(environment)], check=True)
                return subprocess.CompletedProcess(command, 0)

            with patch.object(installer.subprocess, "run", side_effect=install_environment):
                with patch.object(installer.Path, "home", return_value=root):
                    installer.install(config, root / "source.json", target, ["codex", "claude"], "uv", False)
            installed = json.loads((target / "config.json").read_text())
            interpreter = installed["runtime"]["python"]
            result = real_run([interpreter, "-c", "import sys; print(sys.prefix)"], check=True, text=True, capture_output=True)
            self.assertEqual(Path(result.stdout.strip()), environment)
            for folder in (".agents", ".claude"):
                settings = json.loads((root / folder / "skills/humantalk/scripts/local_install.json").read_text())
                self.assertEqual(settings["python"], interpreter)
                self.assertEqual(settings["config"], str(target / "config.json"))
            self.assertEqual(existing_installer.read_text(encoding="utf-8"), "Bootstrap already in place")
            self.assertTrue((root / ".claude/skills/humantalk-install/SKILL.md").is_file())
            install_source = json.loads((root / ".claude/skills/humantalk-install/scripts/install_source.json").read_text())
            self.assertEqual(Path(install_source["package_root"]), ROOT)
            self.assertEqual(Path(install_source["target"]), target)

    def test_failed_dependency_update_restores_previous_install(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.prepare_install_config(root)
            target = root / "install"
            for name in ("venv", "runtime", "assets"):
                (target / name).mkdir(parents=True)
                (target / name / "original").write_text(name)
            installer.write_config(target / "config.json", config)
            with patch.object(installer, "stop_existing_service"):
                with patch.object(installer.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "uv")):
                    with self.assertRaises(subprocess.CalledProcessError):
                        installer.install(config, root / "source.json", target, [], "uv", True)
            for name in ("venv", "runtime", "assets"):
                self.assertEqual((target / name / "original").read_text(), name)
            self.assertEqual(json.loads((target / "config.json").read_text()), config)
            self.assertFalse((target / ".install.lock").exists())

    def test_service_stop_failure_preserves_unmoved_install(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.prepare_install_config(root)
            target = root / "install"
            (target / "venv").mkdir(parents=True)
            (target / "venv/original").write_text("unchanged")
            installer.write_config(target / "config.json", config)
            with patch.object(installer, "stop_existing_service", side_effect=ValueError("still running")):
                with self.assertRaisesRegex(ValueError, "still running"):
                    installer.install(config, root / "source.json", target, [], "uv", True)
            self.assertEqual((target / "venv/original").read_text(), "unchanged")
            self.assertEqual(json.loads((target / "config.json").read_text()), config)

    def test_partial_backup_failure_restores_moved_and_unmoved_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self.prepare_install_config(root)
            target = root / "install"
            for name in ("venv", "runtime", "assets"):
                (target / name).mkdir(parents=True)
                (target / name / "original").write_text(name)
            installer.write_config(target / "config.json", config)
            replace = installer.os.replace

            def fail_second_backup(source, destination):
                if Path(source) == target / "runtime":
                    raise OSError("backup failed")
                return replace(source, destination)

            with patch.object(installer, "stop_existing_service"):
                with patch.object(installer.os, "replace", side_effect=fail_second_backup):
                    with self.assertRaisesRegex(OSError, "backup failed"):
                        installer.install(config, root / "source.json", target, [], "uv", True)
            for name in ("venv", "runtime", "assets"):
                self.assertEqual((target / name / "original").read_text(), name)
            self.assertEqual(json.loads((target / "config.json").read_text()), config)

    def test_changing_model_source_clears_stale_revision(self):
        arguments = ["install.py", "--base-model", "example/new-base", "--adapter", "", "--uv", "uv"]
        with patch.object(installer.sys, "argv", arguments):
            with patch.object(installer, "install") as execute:
                self.assertEqual(installer.main(), 0)
                model = execute.call_args.args[0]["model"]
                self.assertIsNone(model["base_revision"])
                self.assertEqual(model["adapter"], "")

    def test_intel_mac_is_rejected_before_installation(self):
        config = self.config()
        config["checkpoint_status"] = "test_fixture"
        config["model"]["base_model"] = "example/model"
        with patch.object(installer.sys, "platform", "darwin"):
            with patch.object(installer.platform, "machine", return_value="x86_64"):
                with patch.object(installer.subprocess, "run") as process:
                    with self.assertRaisesRegex(ValueError, "Intel Mac"):
                        installer.install(config, ROOT / "release_config.json", Path("unused"), [], "uv", False)
                    process.assert_not_called()

    def test_non_humantalk_service_does_not_trigger_model_launch(self):
        config = self.config()
        config["model"]["base_model"] = "/example/model"
        config["service"]["token"] = "test-key"
        with patch.object(runtime, "api_request", return_value={"status": "different service"}):
            with patch.object(runtime.subprocess, "Popen") as process:
                with self.assertRaisesRegex(runtime.ServiceError, "未返回 HumanTalk"):
                    runtime.ensure_server(config, ROOT / "release_config.json")
                process.assert_not_called()

    def test_skill_registration_uses_user_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.object(installer.Path, "home", return_value=home):
                destination = installer.register_skill("codex", home / "runtime", home / "python", False)
                self.assertEqual(Path(destination), home / ".agents/skills/humantalk")
                self.assertTrue((Path(destination) / "scripts/local_install.json").is_file())
                with self.assertRaisesRegex(ValueError, "目录已存在"):
                    installer.register_skill("codex", home / "runtime", home / "python", False)

    def test_install_config_is_atomic_and_private(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "config.json"
            installer.write_config(file, self.config())
            self.assertEqual(json.loads(file.read_text())["schema_version"], 1)
            if runtime.os.name != "nt":
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)

    def test_skill_copy_failure_keeps_existing_skill(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            destination = home / ".claude/skills/humantalk"
            destination.mkdir(parents=True)
            original = destination / "SKILL.md"
            original.write_text("existing skill", encoding="utf-8")
            with patch.object(installer.Path, "home", return_value=home):
                with patch.object(installer.shutil, "copytree", side_effect=OSError("copy failed")):
                    with self.assertRaises(OSError):
                        installer.register_skill("claude", home / "runtime", home / "python", True)
            self.assertEqual(original.read_text(encoding="utf-8"), "existing skill")
            self.assertEqual(list(destination.parent.iterdir()), [destination])

    def test_loopback_protocol_and_authentication(self):
        class FakeRunner:
            def polish(self, text):
                return runtime.validate_source(text)

        config = self.config()
        config["service"]["token"] = "local-test-key"
        context = {"token": "local-test-key", "runner": FakeRunner(), "last_activity": 0, "stop": False}
        handler = partial(runtime.LocalHandler, context=context)
        server = HTTPServer(("127.0.0.1", 0), handler)
        config["service"]["port"] = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertEqual(runtime.api_request(config, "/health"), {"status": "ready"})
            source = "# 测试\n\n正文、数字 42 和 `path/file`。\n"
            self.assertEqual(runtime.api_request(config, "/polish", {"text": source})["text"], source)
            wrong_key = self.config()
            wrong_key["service"]["port"] = server.server_port
            wrong_key["service"]["token"] = "wrong-key"
            with self.assertRaisesRegex(runtime.ServiceError, "认证失败"):
                runtime.api_request(wrong_key, "/health")
            self.assertEqual(runtime.api_request(config, "/shutdown", {})["status"], "stopping")
            self.assertTrue(context["stop"])
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
