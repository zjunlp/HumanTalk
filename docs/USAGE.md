# 使用说明

本文是 HumanTalk 的完整使用手册：怎样选择运行方式、安装、调用、部署成服务，以及速度和排错。项目介绍见 [README](../README.md)，智能体代装流程见 [AGENTS.md](../AGENTS.md)。

## 选择运行方式

| 方式 | 适用设备 | 模型文件 | 首次下载 |
| --- | --- | --- | ---: |
| transformers | NVIDIA 显卡，空闲显存合计约 28 GB 以上 | bf16 合并权重 | 23.4 GB |
| llama.cpp | Apple Silicon Mac、CPU、显存较小的显卡 | GGUF（默认 Q4_K_M） | 7.4–23.8 GB |
| Ollama | 已经在用 Ollama 的设备 | GGUF + 仓库提供的 Modelfile | 7.4–23.8 GB |
| 已有服务 | 任何能访问 OpenAI 兼容服务的机器 | 由服务端加载 | — |

使用 llama.cpp 或 Ollama 时，按内存选 GGUF：

| 文件（`--quant`） | 大小 | 实测峰值内存 ¹ | 建议内存 | 说明 |
| --- | ---: | ---: | ---: | --- |
| `Q8_0` | 12.7 GB | 14.3 GB | ≥ 24 GB | 抽查的测试样本上与 bf16 输出几乎一致，**内存够时首选** |
| `Q6_K` | 9.8 GB | 11.4 GB | ≥ 16 GB | 质量接近 Q8_0 |
| `Q4_K_M`（默认） | 7.4 GB | 14.2 GB ² | ≥ 16 GB | 体积最小；偶尔改得不如 Q8_0 准确（例如多加一两个原文没有的词） |
| `bf16` | 23.8 GB | 25.2 GB | ≥ 32 GB | 无损，一般不需要 |

¹ Linux 服务器（Intel Xeon Gold 6348，纯 CPU，16k 上下文）上 `llama-server` 的最大常驻内存；Apple Silicon 尚未实测。
² x86 CPU 上 llama.cpp 会把 Q4_K 权重重排成更快的格式，内存里相当于多一份；不重排时（Mac、GPU）峰值内存约为文件大小加 1.5 GB。

内存低于 16 GB 的设备不建议运行。“建议内存”已给系统和其他程序留出余量，内存紧张时优先选较小的文件。

模型仓库 [WangHX2026/HumanTalk](https://huggingface.co/WangHX2026/HumanTalk) 中，根目录是 bf16 合并权重（`model-0000*-of-00007.safetensors` 等），另有上表四个 GGUF，以及只含 LoRA 的 `lora/` 目录（262 MB，配合 `google/gemma-4-12B-it` 使用，见下文 [Python](#python)）。

## 安装

```bash
git clone https://github.com/zjunlp/HumanTalk.git
cd HumanTalk
pip install -e .
humantalk install
```

`humantalk install` 是安装向导，分五步：

1. **扫描设备**：系统、内存、NVIDIA 显卡和空闲显存、模型缓存所在磁盘的剩余空间，以及已经装好的 transformers、llama-server、Ollama、Claude Code、Codex。
2. **选择运行方式**：transformers、llama.cpp、Ollama 或已有服务；选 llama.cpp 或 Ollama 时再选模型文件。向导按上一节的规则标出推荐项。
3. **安装依赖**：transformers 用 pip 安装到当前 Python 环境；llama.cpp 在 macOS 上用 Homebrew、Windows 上用 winget，其他情况从 GitHub 下载官方预编译包到 `~/.cache/humantalk/llama.cpp/`；Ollama 会下载所选 GGUF 并创建 `humantalk` 模型。每条命令执行前都会先确认。选择保存在 `~/.config/humantalk/config.json`（Windows 为 `%APPDATA%\humantalk\config.json`），之后 `humantalk polish` 默认使用它，命令行参数仍可覆盖。
4. **自检**：润色一句测试文本，第一次运行会下载模型。
5. **接入 Claude Code / Codex**：检测到 `~/.claude` 或 `~/.codex` 时询问是否安装 Skill。

智能体或脚本可以用非交互方式运行，未指定的问题都取推荐答案：

```bash
humantalk install --yes                                          # 全部采用推荐
humantalk install --yes --backend llamacpp --quant Q8_0 --skill none
humantalk install --yes --backend server --server-url http://127.0.0.1:8000/v1
humantalk install --dry-run                                      # 只演示，不执行、不保存
```

`humantalk doctor` 可以随时查看本机的运行环境和已保存的设置。

### 手动安装

**NVIDIA 显卡（transformers）**

```bash
pip install -e '.[transformers]'   # torch、transformers>=5.23、accelerate
```

**Mac / CPU / 小显存（llama.cpp）**

```bash
pip install -e .                   # 不需要额外依赖
brew install llama.cpp             # macOS
```

Windows 可用 `winget install llama.cpp`，Linux 从 [llama.cpp 发布页](https://github.com/ggml-org/llama.cpp/releases) 下载预编译包。`llama-server` 不在 PATH 中时，用 `--llama-server <路径>` 或环境变量 `HUMANTALK_LLAMA_SERVER` 指定。默认使用 Q4_K_M，内存 ≥ 24 GB 时建议加 `--quant Q8_0`。

**Ollama**：见下文 [部署为服务](#部署为服务)。

### 模型下载

模型在第一次运行时自动从 Hugging Face 下载并缓存，之后不再下载：transformers 使用 Hugging Face 的缓存目录（`~/.cache/huggingface`，可用 `HF_HOME` 修改），llama.cpp 使用它自己的缓存目录。下载完成前不要中断。

国内下载慢时，在命令前加 `HF_ENDPOINT=https://hf-mirror.com`，transformers、llama.cpp 和 `hf` 命令都会改从镜像站下载：

```bash
HF_ENDPOINT=https://hf-mirror.com humantalk polish draft.md -o polished.md
```

## 命令行

```bash
humantalk polish draft.md -o polished.md        # 润色文件
cat draft.md | humantalk polish > polished.md   # 标准输入 / 标准输出
humantalk polish draft.md --backend llamacpp --quant Q8_0
humantalk polish draft.md --gguf ./humantalk-12b-Q4_K_M.gguf   # 使用本地 GGUF
humantalk polish draft.md --server-url http://127.0.0.1:8000/v1  # 使用已有服务
```

| 参数 | 说明 |
| --- | --- |
| `-o, --output` | 输出文件；省略时写到标准输出。只有整篇处理成功后才写入 |
| `--backend` | `auto`、`transformers`、`llamacpp`；默认用 `humantalk install` 保存的设置，没有时为 `auto`（空闲显存 ≥ 28 GB 用 transformers，否则 llama.cpp） |
| `--quant` | llama.cpp 使用的 GGUF；默认用保存的设置，没有时为 `Q4_K_M` |
| `--gguf` | 使用本地 GGUF 文件 |
| `--llama-server` | `llama-server` 的路径，也可以设置环境变量 `HUMANTALK_LLAMA_SERVER` |
| `--server-url`、`--model` | 连接已有的 OpenAI 兼容服务及其模型名；需要鉴权时设置环境变量 `HUMANTALK_API_KEY` |
| `--max-chars` | 超过该字数的文稿按段落切分后逐段润色，默认 6000 |
| `--no-split` | 不切分，整篇一次处理（无论多长） |
| `--no-retry` | 不重写坏块（见下文） |
| `--json` | 输出 JSON 统计；未指定 `-o` 时，润色结果放在 JSON 的 `text` 字段 |
| `-q, --quiet` | 不打印进度 |

输入和输出都是 UTF-8 文本，支持 Markdown。失败时退出码非 0，标准错误中有以 `[humantalk] error:` 开头的说明。

### 接入 Claude Code / Codex

```bash
humantalk install-skill                    # 装到本机已有的 Claude Code（~/.claude）和 Codex（~/.codex）
humantalk install-skill --target claude    # 只装 Claude Code；--target codex 只装 Codex，--target all 两个都装
humantalk install-skill --dir ./skills     # 装到指定的 skills 目录（Skill 放在 ./skills/humantalk）
humantalk install-skill --uninstall        # 卸载
```

Skill 会装到 `skills/humantalk/SKILL.md`。会识别环境变量 `CLAUDE_CONFIG_DIR` 和 `CODEX_HOME`。重新运行会就地更新；目标位置已有不是 HumanTalk Skill 的同名目录时会停下，需要加 `--force` 才覆盖。装好后重启 Claude Code / Codex。

### 长文处理

训练样本最长约 6,000 字，其中一部分场景是整篇文章。6,000 字以内的文稿整篇处理；更长的文稿在空行处切分，尽量从标题处开始新的一段，代码块不会被切开，切分处的空行原样保留。纯代码、纯英文等不含中文的片段直接保留，不送入模型。

不建议把 `--max-chars` 调得太小：模型看到的是不完整的文章时，容易自行补充标题、扩写内容。

### 坏块重写

每一段输出都会做几项简单检查，不合格的视为坏块：输出为空、达到长度上限被截断、残留对话模板标记（如 `<|channel>`）、长度不到原文的一半或超过两倍。坏块会用小幅采样（temperature 0.7）重写一次；仍不合格时，这一段保留原文，并在标准错误里给出提示。用 `--no-retry` 可以关闭重写。

这些检查只看格式，不检查意思是否改变，交付前仍需对照原文核对。

### JSON 统计

```bash
humantalk polish draft.md -o polished.md --json
```

```json
{
 "input": "draft.md", "output": "polished.md", "backend": "transformers",
 "split": true, "max_chars": 6000,
 "chunks": 3, "polished": 2, "skipped_no_chinese": 1, "retried": 0, "kept_original": 0,
 "chars_in": 8123, "chars_out": 8311, "seconds": 95.2,
 "chunk_stats": [
  {"index": 0, "chars_in": 5980, "chars_out": 6102, "status": "ok", "problems": [], "similarity": 0.81, "seconds": 70.4},
  ...
 ]
}
```

`status` 为 `ok`（一次通过）、`retried`（重写后通过）、`kept_original`（两次都不合格，保留原文）或 `skipped_no_chinese`（不含中文，未送入模型）；`problems` 列出被判为坏块的原因；`similarity` 是输出与原文的字符相似度（0–1），数值很低说明改动很大，值得重点核对。

## Python

用本仓库的封装（自动切分长文、重写坏块）：

```python
from humantalk import Polisher
from humantalk.backends import TransformersBackend, LlamaCppBackend, ServerBackend

with Polisher(TransformersBackend()) as p:          # 或 LlamaCppBackend(quant="Q8_0")、ServerBackend("http://127.0.0.1:8000/v1")
    print(p.polish("本研究对64个样本进行了分析，结果。准确率提升明显，可能与数据分布的变化有关。"))
```

直接用 transformers（需要 `transformers>=5.23`，支持 Gemma 4）：

```python
import torch
from transformers import AutoTokenizer, Gemma4UnifiedForConditionalGeneration

repo = "WangHX2026/HumanTalk"
tok = AutoTokenizer.from_pretrained(repo)
model = Gemma4UnifiedForConditionalGeneration.from_pretrained(repo, dtype=torch.bfloat16, device_map="auto")

draft = "……待润色的中文……"
messages = [{"role": "user", "content": draft}]
inputs = tok.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt", return_dict=True).to(model.device)
out = model.generate(**inputs, max_new_tokens=4096)  # generation_config 默认贪心解码
print(tok.decode(out[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True))
```

只用 LoRA：先加载 `google/gemma-4-12B-it`，再 `PeftModel.from_pretrained(model, "WangHX2026/HumanTalk", subfolder="lora")`。要用本仓库的分词器（`AutoTokenizer.from_pretrained("WangHX2026/HumanTalk")`），它的对话模板内置了系统提示词；基模的分词器没有，需要自己在 messages 里加上 `humantalk/prompt.py` 中的系统提示词。

## 部署为服务

需要连续处理多篇文稿，或让多个程序、智能体共用一个模型时，可以部署成 OpenAI 兼容服务，避免每次重新加载模型。

**调用约定**：模型的对话模板内置了训练时的系统提示词，请求中没有 system 消息时自动使用，所以**只需把原文作为用户消息发送**，不要加“请润色以下内容”之类的说明。HumanTalk 训练和评测时都用贪心解码；vLLM 和 llama-server 默认如此，其他客户端（如 LM Studio）请显式设置 `temperature=0`。

**vLLM**

```bash
vllm serve WangHX2026/HumanTalk --served-model-name humantalk --max-model-len 16384 \
  --limit-mm-per-prompt '{"image":0,"audio":0,"video":0}'
```

**llama.cpp**

```bash
llama-server -hf WangHX2026/HumanTalk:Q4_K_M --jinja -c 16384 --port 8080
```

HumanTalk 训练时不开思考模式。GGUF 内置的对话模板已固定关闭思考，不需要额外参数；如果换用基模自带的模板，需要加 `--chat-template-kwargs '{"enable_thinking":false}'`，否则模型会先输出一段思考过程。

**Ollama**（已用 Ollama 0.40.21 实测）

`humantalk install --backend ollama` 会自动完成下面的步骤。手动配置时注意两点：

- Ollama 用内置的 gemma4 渲染器拼接提示，不使用 GGUF 自带的对话模板。必须使用仓库提供的 [Modelfile](../integrations/ollama/Modelfile) 补上系统提示词，否则模型会像聊天助手一样解释原文、给出多个版本，而不是润色。
- 这个渲染器默认开启思考，每次请求都要关闭，否则模型会先输出几百个 token 的英文思考，速度慢，结果也不是训练时的设置。

```bash
hf download WangHX2026/HumanTalk humantalk-12b-Q4_K_M.gguf --local-dir integrations/ollama
cd integrations/ollama
ollama create humantalk -f Modelfile
ollama run humantalk --think=false "……待润色的中文……"
```

API 调用时，`/api/chat` 加 `"think": false`，OpenAI 兼容接口 `/v1/chat/completions` 加 `"reasoning_effort": "none"`（这个接口上 `"think": false` 无效）。`humantalk polish --server-url http://127.0.0.1:11434/v1 --model humantalk` 会自动识别 Ollama 并关闭思考。

**用 OpenAI 客户端调用**

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="none")  # llama-server 为 8080，Ollama 为 11434
resp = client.chat.completions.create(
    model="humantalk",
    temperature=0,
    messages=[{"role": "user", "content": "……待润色的中文……"}],
    # 调用 Ollama 时再加：extra_body={"reasoning_effort": "none"}
)
print(resp.choices[0].message.content)
```

用 `humantalk` 命令行调用服务：`humantalk polish draft.md --server-url http://127.0.0.1:8000/v1`。

## 速度

单个请求，不含模型加载：

| 运行方式 | 硬件 | 生成速度 | 300 字中文 | 1,400 字中文 |
| --- | --- | ---: | ---: | ---: |
| vLLM（bf16） | NVIDIA A800 | 28–37 token/s | 7 秒 | 28 秒 |
| transformers（bf16） | NVIDIA A800 | 13 token/s | 15 秒 | 79 秒 |
| llama.cpp Q4_K_M | Intel Xeon Gold 6348，32 线程，纯 CPU | 10 token/s | 20 秒 | 2.0 分钟 |
| llama.cpp Q8_0 | 同上 | 8 token/s | 29 秒 | 2.7 分钟 |

Apple Silicon 尚未实测。`humantalk polish` 每次调用都会重新加载模型（本地已有模型时，transformers 约 1–2 分钟，llama.cpp 约 30–70 秒）；连续处理多篇文稿时，先部署成服务，再用 `--server-url` 调用。

## 排错

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `no usable inference backend found` | 既没有足够空闲显存的 NVIDIA 显卡，也找不到 `llama-server` | 运行 `humantalk install`；或按[手动安装](#手动安装)装好 transformers 依赖或 llama.cpp；或用 `--server-url` |
| `llama-server not found` | llama.cpp 未安装或不在 PATH | 运行 `humantalk install`；或安装 llama.cpp 后用 `--llama-server <路径>` / 环境变量 `HUMANTALK_LLAMA_SERVER` 指定 |
| 下载很慢、超时、连接失败 | 网络访问 Hugging Face 受限 | 在命令前加 `HF_ENDPOINT=https://hf-mirror.com` 后重试 |
| `llama-server failed to start` 且日志里有 model loading error | 模型文件下载不完整或损坏 | 删除 llama.cpp 缓存中的该文件后重新运行；日志在 `~/.cache/humantalk/llama-server.log` |
| `the transformers backend needs extra dependencies`，或找不到 `Gemma4UnifiedForConditionalGeneration` | 未安装依赖，或 transformers 版本低于 5.23 | `pip install -e '.[transformers]'`；必要时 `pip install -U 'transformers>=5.23'` |
| CUDA out of memory | 空闲显存不足（共享 GPU 上常被其他进程占用） | 用 `CUDA_VISIBLE_DEVICES` 指定空闲的卡，或改用 `--backend llamacpp` |
| 输出为空，或先输出一段英文分析 | 运行时打开了思考模式（例如用了基模自带的模板） | 使用本仓库的模型文件和分词器；自己起 llama-server 时加 `--chat-template-kwargs '{"enable_thinking":false}'` |
| Ollama 先输出大段英文思考、速度很慢，或正文为空 | Ollama 默认开启思考 | 见上文 Ollama 部分的关闭方法；或改用 `humantalk --server-url` 调用 |
| 模型在解释、总结原文，而不是润色 | 系统提示词丢失：Ollama 没用仓库的 Modelfile，或用了基模的分词器 / 模板 | Ollama 用仓库的 Modelfile 重新 `ollama create`；transformers 使用 `WangHX2026/HumanTalk` 的分词器 |
| `the output hit the length limit` | 单段过长，生成达到上限 | 调小 `--max-chars`（如 3000）后重试 |
| 警告 `chunk(s) kept their original text` | 某段两次输出都不合格 | 用 `--json` 查看该段的 `problems`；可调小 `--max-chars` 重试，或保留原文交付 |
| 速度很慢 | 纯 CPU 运行 12B 模型本身较慢（见[速度](#速度)） | 有 GPU 时用 transformers；连续处理多篇时部署成服务 |
| 输出质量明显不如预期 | 使用了 Q4_K_M | 内存允许时改用 `--quant Q8_0` 或 `Q6_K` |
