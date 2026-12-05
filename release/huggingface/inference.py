"""Run HumanTalk inference locally without starting a service."""
import argparse
from pathlib import Path
import sys

from runtime.humantalk_local import ModelRunner, load_config, validate_source, write_output


def main():
    parser = argparse.ArgumentParser(description="用本地 HumanTalk 模型润色 UTF-8 文档")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("inference_config.json"))
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        source = validate_source(args.input.read_text(encoding="utf-8"))
        config, config_file = load_config(args.config)
        write_output(args.output, ModelRunner(config, config_file).polish(source))
    except (OSError, ValueError, KeyError, ImportError) as error:
        print("HumanTalk 错误 " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
