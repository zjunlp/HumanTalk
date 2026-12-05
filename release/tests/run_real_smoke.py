"""Run short synthetic cases through the real model and loopback protocol."""
import argparse
from copy import deepcopy
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import subprocess
import sys
import time

try:
    import resource
except ImportError:
    resource = None


def code_blocks(text):
    return re.findall(r"(?m)^```[^\n]*\n.*?^```[ \t]*$", text, flags=re.DOTALL)


def emit(message):
    try:
        print(message, flush=True)
    except BrokenPipeError:
        pass


def markdown_markers(text):
    markers = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r"^ {0,3}(#{1,6})[ \t]+", line)
        if heading:
            markers.append("heading:" + str(len(heading.group(1))))
        item = re.match(r"^ {0,3}([-+*]|\d+[.)])[ \t]+", line)
        if item:
            markers.append("list:unordered" if item.group(1) in ("-", "+", "*") else "list:ordered")
    return markers


def check_output(case, answer):
    missing = [literal for literal in case["protected_literals"] if literal not in answer]
    headings = [heading for heading in case["headings"] if heading not in answer.splitlines()]
    return {
        "missing_protected_literals": missing,
        "changed_or_missing_exact_heading_lines": headings,
        "heading_and_list_markers_unchanged": markdown_markers(case["source"]) == markdown_markers(answer),
        "code_blocks_unchanged": code_blocks(case["source"]) == code_blocks(answer),
        "nonempty": bool(answer.strip()),
        "requires_manual_semantic_review": True
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--include-readme", type=Path)
    parser.add_argument("--cpu-threads", type=int, default=8)
    args = parser.parse_args()
    if not 1 <= args.cpu_threads <= 8:
        raise ValueError("CPU validation threads must be between 1 and 8")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    specification = importlib.util.spec_from_file_location("humantalk_local", args.runtime)
    runtime = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(runtime)
    config, config_file = runtime.load_config(args.config)
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    if args.include_readme:
        source = args.include_readme.read_text(encoding="utf-8")
        literals = ["gemma-4-12b_lora_sft_v003_ABG", "checkpoint-1616", "gemma-4-12B-it",
                    "6,453", "12,288", "1e-4", "r=16", "alpha=32", "dropout=0.05"]
        cases.append({
            "id": "project_readme",
            "kind": "complete_project_readme_snapshot",
            "source": source,
            "protected_literals": [literal for literal in literals if literal in source] +
                                  re.findall(r"\]\(([^)\s]+)\)", source),
            "headings": [line for line in source.splitlines() if re.match(r"^#{1,6} ", line)]
        })
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = str(args.cpu_threads)
    for name in ("base_model", "adapter", "chat_template", "system_prompt"):
        if config["model"].get(name):
            config["model"][name] = str(runtime.local_path(config["model"][name], config_file))
    config["runtime"]["python"] = sys.executable
    config["service"]["token"] = secrets.token_urlsafe(32)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        config["service"]["port"] = reservation.getsockname()[1]
    private_config = args.output_dir.resolve() / "native_config.json"
    runtime.write_output(private_config, json.dumps(config, ensure_ascii=False, indent=2))
    if os.name != "nt":
        private_config.chmod(0o600)
    report = {
        "scope": "production automatic startup, real model, authenticated loopback HTTP, idle exit",
        "platform": platform.platform(),
        "python": platform.python_version(),
        "device": config["runtime"]["device"],
        "cpu_threads": args.cpu_threads,
        "packages": {name: importlib.metadata.version(name) for name in
                     ("torch", "transformers", "peft", "accelerate", "safetensors")},
        "model": config["model"],
        "checkpoint": config["selected_checkpoint"],
        "generation": {"do_sample": False, "max_new_tokens": config["runtime"]["max_new_tokens"],
                       "max_sequence_length": config["runtime"]["max_sequence_length"]},
        "cases": [],
        "language_quality_status": "manual review pending"
    }
    started = time.monotonic()
    processes = []
    original_popen = runtime.subprocess.Popen

    def record_launch(*arguments, **keywords):
        process = original_popen(*arguments, **keywords)
        processes.append(process)
        return process

    try:
        emit("Starting the production service with actual base model and LoRA")
        runtime.subprocess.Popen = record_launch
        try:
            runtime.ensure_server(config, private_config)
        finally:
            runtime.subprocess.Popen = original_popen
        report["startup_seconds"] = round(time.monotonic() - started, 3)
        report["health"] = runtime.api_request(config, "/health")
        wrong_key = deepcopy(config)
        wrong_key["service"]["token"] = "deliberately-wrong-validation-key"
        try:
            runtime.api_request(wrong_key, "/health")
            report["wrong_key_rejected"] = False
        except runtime.ServiceError:
            report["wrong_key_rejected"] = True
        for case in cases:
            entry = {"id": case["id"], "kind": case["kind"], "source_characters": len(case["source"]),
                     "source_sha256": hashlib.sha256(case["source"].encode("utf-8")).hexdigest()}
            runtime.write_output(args.output_dir / (case["id"] + "_input.md"), case["source"])
            started = time.monotonic()
            try:
                response = runtime.api_request(config, "/polish", {"text": case["source"]},
                                               timeout=config["runtime"]["request_timeout_seconds"])
                answer = response["text"]
                checks = check_output(case, answer)
                entry.update({"status": "generated", "checks": checks,
                              "output_characters": len(answer)})
                runtime.write_output(args.output_dir / (case["id"] + ".md"), answer)
            except (OSError, ValueError, KeyError) as error:
                entry.update({"status": "error", "error": str(error)})
            entry["seconds"] = round(time.monotonic() - started, 3)
            report["cases"].append(entry)
            emit(json.dumps(entry, ensure_ascii=False))
        deadline = time.monotonic() + config["runtime"]["idle_seconds"] + 30
        while processes and processes[0].poll() is None and time.monotonic() < deadline:
            time.sleep(1)
        report["idle_seconds_tested"] = config["runtime"]["idle_seconds"]
        report["idle_exit_observed"] = bool(processes and processes[0].poll() == 0)
    except (OSError, ValueError, KeyError) as error:
        report["service_error"] = str(error)
        emit(json.dumps({"service_error": str(error)}, ensure_ascii=False))
    finally:
        runtime.subprocess.Popen = original_popen
        for process in processes:
            if process.poll() is None:
                try:
                    runtime.api_request(config, "/shutdown", {}, timeout=5)
                    process.wait(timeout=15)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        config["service"]["token"] = None
        runtime.write_output(args.output_dir / "native_config.redacted.json", json.dumps(config, ensure_ascii=False, indent=2) + "\n")
        private_config.unlink(missing_ok=True)
    report["model_process_peak_rss_kib_linux"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss if resource and platform.system() == "Linux" else None
    report["all_generated"] = len(report["cases"]) == len(cases) and all(entry["status"] == "generated" for entry in report["cases"])
    report["functional_checks_passed"] = report["all_generated"] and report.get("wrong_key_rejected", False) and report.get("idle_exit_observed", False)
    runtime.write_output(args.output_dir / "report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0 if report["functional_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
