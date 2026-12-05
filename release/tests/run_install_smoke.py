"""Install actual dependencies and skills into isolated test directories."""
import argparse
import importlib.util
import json
from pathlib import Path
import platform
import subprocess
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--uv", required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "release_config.json")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    folder = args.output_dir.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    specification = importlib.util.spec_from_file_location("installer", ROOT / "install.py")
    installer = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(installer)
    config_file = args.config.expanduser().resolve()
    config = json.loads(config_file.read_text(encoding="utf-8"))
    target = folder / "installation"
    report = {"platform": platform.platform(), "scope": "isolated real dependency installation, update, skill registration and dispatch",
              "model_inference": "not executed", "framework_agent_invocation": "not executed"}
    try:
        with patch.object(installer.Path, "home", return_value=folder / "skill-home"):
            installer.install(config, config_file, target, ["codex", "claude"], args.uv, False)
            installer.install(config, config_file, target, ["codex", "claude"], args.uv, True)
        installed = json.loads((target / "config.json").read_text(encoding="utf-8"))
        python = installed["runtime"]["python"]
        probe = subprocess.run(
            [python, "-c", "import json,sys,torch,transformers,peft; print(json.dumps({'prefix':sys.prefix,'torch':torch.__version__,'transformers':transformers.__version__,'peft':peft.__version__}))"],
            capture_output=True, text=True, encoding="utf-8", check=True
        )
        report["environment"] = json.loads(probe.stdout)
        if Path(report["environment"]["prefix"]) != target / "venv":
            raise ValueError("Installed interpreter lost its virtual environment")
        doctor = subprocess.run(
            [python, str(target / "runtime/humantalk_local.py"), "doctor", "--config", str(target / "config.json")],
            capture_output=True, text=True, encoding="utf-8", check=True
        )
        report["doctor"] = json.loads(doctor.stdout)
        empty = folder / "empty.md"
        empty.write_text("", encoding="utf-8")
        report["skill_dispatch"] = {}
        for name in (".agents", ".claude"):
            skills = folder / "skill-home" / name / "skills"
            if not (skills / "humantalk-install/SKILL.md").is_file():
                raise ValueError("Installation Skill was not registered in " + str(skills))
            script = skills / "humantalk/scripts/polish.py"
            response = subprocess.run([python, str(script), "--input", str(empty), "--output", str(folder / "unused.md")],
                                      capture_output=True, text=True, encoding="utf-8")
            passed = response.returncode == 2 and "输入文本为空" in response.stderr
            report["skill_dispatch"][name] = {"empty_input_reaches_runtime": passed}
            if not passed:
                raise ValueError("Skill dispatch failed " + response.stderr)
        report["passed"] = all(report["doctor"]["packages"].values())
    except Exception as error:
        report.update(passed=False, error=str(error))
        raise
    finally:
        (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
