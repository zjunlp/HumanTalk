"""Use the Python runtime selected by the HumanTalk installer."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description="调用本地 HumanTalk")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    settings = Path(__file__).with_name("local_install.json")
    try:
        config = json.loads(settings.read_text(encoding="utf-8"))
        if not Path(config["python"]).is_file():
            raise ValueError("安装环境中的 Python 已丢失，请重新运行安装程序")
        command = [config["python"], config["runtime"], "polish", "--config", config["config"],
                   "--input", str(args.input.resolve()), "--output", str(args.output.resolve())]
        return subprocess.run(command, check=False).returncode
    except (OSError, ValueError, KeyError) as error:
        print("HumanTalk Skill 配置错误，请先运行本地安装程序。详情 " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
