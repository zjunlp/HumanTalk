"""Local HumanTalk inference and an authenticated loopback client."""
from __future__ import annotations

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


def default_config():
    return Path.home() / ".humantalk" / "config.json"


def load_config(file):
    file = Path(file).expanduser().resolve()
    config = json.loads(file.read_text(encoding="utf-8"))
    if config.get("schema_version") != 1:
        raise ValueError("配置 schema_version 必须为 1")
    service = config["service"]
    if service["host"] != "127.0.0.1":
        raise ValueError("本地服务 host 必须为 127.0.0.1")
    if not 1 <= service["port"] <= 65535:
        raise ValueError("服务端口超出范围")
    for name in ("max_sequence_length", "max_new_tokens", "idle_seconds", "startup_timeout_seconds", "request_timeout_seconds"):
        value = config["runtime"][name]
        if not isinstance(value, (int, float)) or value <= 0:
            raise ValueError("运行参数必须为正数 " + name)
    return config, file


def local_path(value, config_file):
    result = Path(value).expanduser()
    if not result.is_absolute():
        result = config_file.parent / result
    return result.resolve()


def validate_source(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("输入文本为空")
    return text


def validate_answer(token_ids, stop_ids, text, generation_limit):
    if not token_ids:
        raise ValueError("模型返回了空输出")
    if token_ids[-1] not in stop_ids:
        if len(token_ids) >= generation_limit:
            raise ValueError("生成达到 token 上限，请增加可用序列长度或输出长度后重试")
        raise ValueError("输出缺少回答结束标记，请检查分词器和模型配置")
    if not text.strip():
        raise ValueError("模型返回了空正文")
    return text


def check_model_memory(base, device, dtype, torch):
    import psutil
    from safetensors import safe_open

    index = base / "model.safetensors.index.json"
    if index.is_file():
        names = set(json.loads(index.read_text(encoding="utf-8"))["weight_map"].values())
        files = [base / name for name in names]
    else:
        files = [base / "model.safetensors"]
    parameters = 0
    for file in files:
        with safe_open(str(file), framework="pt", device="cpu") as tensors:
            for name in tensors.keys():
                parameters += math.prod(tensors.get_slice(name).get_shape())
    required = parameters * torch.empty((), dtype=dtype).element_size()
    available = torch.cuda.mem_get_info()[0] if device == "cuda" else psutil.virtual_memory().total
    capacity = "空闲显存" if device == "cuda" else "系统总内存"
    if required >= available:
        raise ValueError(
            f"模型参数至少需要 {required / 1024 ** 3:.1f} GiB，当前{capacity}为 "
            f"{available / 1024 ** 3:.1f} GiB。运行还需要额外内存，请使用容量足够的设备或已适配的量化版本。"
        )


class ModelRunner:
    def __init__(self, config, config_file):
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        import torch
        import transformers

        self.torch = torch
        self.runtime = config["runtime"]
        model_config = config["model"]
        if not model_config["base_model"]:
            raise ValueError("尚未配置发布模型，请先完成本地安装配置")
        base = local_path(model_config["base_model"], config_file)
        if not (base / "config.json").is_file():
            raise ValueError("模型目录中缺少 config.json")
        self.device = self.runtime["device"]
        if self.device == "auto":
            if torch.cuda.is_available():
                self.device = "cuda"
            elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                self.device = "mps"
            else:
                self.device = "cpu"
        if self.device not in ("cpu", "cuda", "mps"):
            raise ValueError("device 应为 auto、cpu、cuda 或 mps")
        dtype = torch.float32
        if self.device == "cuda":
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        elif self.device == "mps":
            dtype = torch.float16
        check_model_memory(base, self.device, dtype, torch)
        self.tokenizer = transformers.AutoTokenizer.from_pretrained(
            str(base), local_files_only=True, trust_remote_code=False
        )
        template = model_config.get("chat_template")
        if template:
            self.tokenizer.chat_template = local_path(template, config_file).read_text(encoding="utf-8")
        if not self.tokenizer.chat_template:
            raise ValueError("分词器缺少聊天模板，请配置训练使用的 chat_template")
        self.prompt = local_path(model_config["system_prompt"], config_file).read_text(encoding="utf-8").strip()
        architecture = transformers.AutoConfig.from_pretrained(
            str(base), local_files_only=True, trust_remote_code=False
        ).architectures or []
        classes = {
            "Gemma4UnifiedForConditionalGeneration": "Gemma4UnifiedForConditionalGeneration",
            "Qwen3_5ForConditionalGeneration": "Qwen3_5ForConditionalGeneration",
        }
        class_name = next((classes[name] for name in architecture if name in classes), None)
        loader = getattr(transformers, class_name) if class_name else transformers.AutoModelForCausalLM
        self.model = loader.from_pretrained(
            str(base), local_files_only=True, trust_remote_code=False,
            torch_dtype=dtype, device_map={"": self.device}
        )
        if model_config.get("adapter"):
            from peft import PeftModel

            adapter = local_path(model_config["adapter"], config_file)
            self.model = PeftModel.from_pretrained(self.model, str(adapter), is_trainable=False)
        self.model.eval()
        configured_eos = self.model.generation_config.eos_token_id
        self.stop_ids = list(configured_eos) if isinstance(configured_eos, (list, tuple)) else []
        if isinstance(configured_eos, int):
            self.stop_ids.append(configured_eos)
        for marker in ("<turn|>", "<|im_end|>"):
            marker_id = self.tokenizer.convert_tokens_to_ids(marker)
            if marker_id is not None and marker_id != self.tokenizer.unk_token_id:
                self.stop_ids.append(marker_id)
        self.stop_ids = list(dict.fromkeys(self.stop_ids))
        if not self.stop_ids:
            raise ValueError("模型配置缺少有效的结束 token")

    def polish(self, text):
        validate_source(text)
        messages = [{"role": "system", "content": self.prompt}, {"role": "user", "content": text}]
        inputs = self.tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True,
            enable_thinking=False, return_tensors="pt", return_dict=True
        )
        input_length = inputs["input_ids"].shape[-1]
        available = self.runtime["max_sequence_length"] - input_length
        if available <= 0:
            raise ValueError("完整输入超过配置的序列长度，请调整运行配置")
        limit = min(self.runtime["max_new_tokens"], available)
        inputs = {name: value.to(self.device) for name, value in inputs.items()}
        with self.torch.inference_mode():
            output = self.model.generate(
                **inputs, do_sample=False, max_new_tokens=limit,
                eos_token_id=self.stop_ids,
                pad_token_id=self.tokenizer.pad_token_id if self.tokenizer.pad_token_id is not None else self.stop_ids[0],
                return_dict_in_generate=False
            )
        generated = output[0, input_length:].tolist()
        text = self.tokenizer.decode(generated, skip_special_tokens=True)
        return validate_answer(generated, self.stop_ids, text, limit)


class LocalHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, context, **kwargs):
        self.context = context
        super().__init__(*args, **kwargs)

    def log_message(self, format_string, *args):
        pass

    def respond(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def authorized(self):
        supplied = self.headers.get("X-HumanTalk-Key", "")
        return secrets.compare_digest(supplied, self.context["token"])

    def do_GET(self):
        if not self.authorized():
            self.respond(403, {"error": "本地服务认证失败"})
        elif self.path == "/health":
            self.respond(200, {"status": "ready"})
        else:
            self.respond(404, {"error": "未知接口"})

    def do_POST(self):
        if not self.authorized():
            self.respond(403, {"error": "本地服务认证失败"})
            return
        if self.path == "/shutdown":
            self.context["stop"] = True
            self.respond(200, {"status": "stopping"})
            return
        if self.path != "/polish":
            self.respond(404, {"error": "未知接口"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError("请求正文长度超出范围")
            request = json.loads(self.rfile.read(length).decode("utf-8"))
            answer = self.context["runner"].polish(validate_source(request.get("text")))
            self.respond(200, {"text": answer})
        except (ValueError, UnicodeError) as error:
            self.respond(400, {"error": str(error)})
        except Exception as error:
            self.respond(500, {"error": str(error)})
        finally:
            self.context["last_activity"] = time.monotonic()


def serve(config, config_file):
    token = config["service"].get("token")
    if not token:
        raise ValueError("本地服务 token 尚未配置，请先运行安装程序")
    context = {"token": token, "last_activity": time.monotonic(), "stop": False}
    handler = partial(LocalHandler, context=context)
    with HTTPServer(("127.0.0.1", config["service"]["port"]), handler) as server:
        server.timeout = 2
        context["runner"] = ModelRunner(config, config_file)
        context["last_activity"] = time.monotonic()
        print("HumanTalk 本地模型已就绪", file=sys.stderr, flush=True)
        while not context["stop"] and time.monotonic() - context["last_activity"] < config["runtime"]["idle_seconds"]:
            server.handle_request()


class ServiceError(ValueError):
    pass


def api_request(config, path, value=None, timeout=2):
    service = config["service"]
    headers = {"X-HumanTalk-Key": service.get("token") or ""}
    body = None
    if value is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        "http://127.0.0.1:" + str(service["port"]) + path, data=body, headers=headers
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8")).get("error", str(error))
        except (ValueError, UnicodeError):
            detail = str(error)
        raise ServiceError(detail) from error
    except (ValueError, UnicodeError) as error:
        raise ServiceError("本地端口返回了无效响应，请检查是否被其他程序占用") from error


def port_open(config):
    try:
        with socket.create_connection(("127.0.0.1", config["service"]["port"]), timeout=1):
            return True
    except OSError:
        return False


def ensure_server(config, config_file):
    if not config["model"].get("base_model") or not config["service"].get("token"):
        raise ValueError("模型和本地服务尚未配置，请先完成安装配置")
    try:
        health = api_request(config, "/health")
        if not isinstance(health, dict) or health.get("status") != "ready":
            raise ServiceError("本地端口未返回 HumanTalk 就绪状态，请检查端口配置")
        return
    except OSError:
        pass
    python = config["runtime"].get("python") or sys.executable
    log = config_file.parent / "service.log"
    options = {"start_new_session": True} if os.name != "nt" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    }
    process = None
    if not port_open(config):
        with log.open("ab") as stream:
            process = subprocess.Popen(
                [python, str(Path(__file__).resolve()), "serve", "--config", str(config_file)],
                stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, **options
            )
    deadline = time.monotonic() + config["runtime"]["startup_timeout_seconds"]
    while time.monotonic() < deadline:
        try:
            if api_request(config, "/health", timeout=1).get("status") == "ready":
                return
        except OSError:
            pass
        if process is not None and process.poll() is not None and not port_open(config):
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 4096))
                lines = stream.read().decode("utf-8", errors="replace").splitlines()
            errors = [line for line in lines if line.startswith("HumanTalk 错误 ")]
            detail = errors[-1].removeprefix("HumanTalk 错误 ") if errors else "模型服务启动失败"
            raise ValueError(detail.rstrip("。") + "。详情见 " + str(log))
        time.sleep(1)
    raise ValueError("模型服务启动超时，详情见 " + str(log))


def write_output(file, text):
    file = file.resolve()
    descriptor, temporary = tempfile.mkstemp(prefix=".humantalk-", dir=file.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.replace(temporary, file)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def doctor(config, config_file):
    base = config["model"].get("base_model")
    model_present = bool(base and (local_path(base, config_file) / "config.json").is_file())
    packages = ["torch", "transformers", "peft", "accelerate", "safetensors"]
    return {
        "config": str(config_file), "platform": sys.platform,
        "model_configured": bool(base), "model_files_present": model_present,
        "packages": {name: importlib.util.find_spec(name) is not None for name in packages},
        "real_model_validation": config.get("validation", {})
    }


def main():
    parser = argparse.ArgumentParser(description="HumanTalk 本地润色工具")
    parser.add_argument("command", choices=["doctor", "serve", "polish"])
    parser.add_argument("--config", type=Path, default=default_config())
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        config, config_file = load_config(args.config)
        if args.command == "doctor":
            print(json.dumps(doctor(config, config_file), ensure_ascii=False, indent=2))
        elif args.command == "serve":
            serve(config, config_file)
        else:
            text = args.input.read_text(encoding="utf-8") if args.input else sys.stdin.read()
            validate_source(text)
            ensure_server(config, config_file)
            result = api_request(
                config, "/polish", {"text": text}, timeout=config["runtime"]["request_timeout_seconds"]
            )
            answer = validate_source(result["text"])
            if args.output:
                write_output(args.output, answer)
            else:
                sys.stdout.write(answer)
    except (OSError, ValueError, KeyError, ImportError) as error:
        print("HumanTalk 错误 " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
