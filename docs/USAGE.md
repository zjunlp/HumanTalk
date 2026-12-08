# 使用说明

本文是 HumanTalk 的完整使用手册：怎样选择运行方式、安装、调用、部署成服务，以及速度和排错。项目介绍见 [README](../README.md)，智能体代装流程见 [AGENTS.md](../AGENTS.md)。

## 选择运行方式

运行方式分两层：先选**部署方式**，再选该部署方式下可用的**推理引擎**。

| 部署方式 | 推理引擎 | 适用设备 | 模型文件 | 下载量 |
| --- | --- | --- | --- | ---: |
| 本机直接运行：每次润色时加载模型，结束后释放资源；适合偶尔使用 | transformers | GPU（NVIDIA CUDA 或 AMD ROCm），空闲显存合计约 28 GB 以上 | bf16 合并权重 | 23.4 GB |
| 同上 | llama.cpp | CPU、Apple Silicon 及各类 GPU，内存 16 GB 以上 | GGUF（按内存选择量化版本） | 7.4–23.8 GB |
| 本机常驻服务：模型常驻后台，润色即时响应；适合频繁使用或供智能体调用 | vLLM | Linux，单张 GPU 空闲显存约 30 GB 以上 | bf16 合并权重 | 23.4 GB |
| 同上 | llama-server | CPU、Apple Silicon 及各类 GPU | GGUF | 7.4–23.8 GB |
| 同上 | Ollama | 任何能运行 Ollama 的设备；未安装时由向导完成安装 | GGUF + 仓库提供的 Modelfile | 7.4–23.8 GB |
| 连接已有服务：模型运行在其他机器或已部署的服务上 | 由服务端决定 | 任何能访问 OpenAI 兼容服务的机器 | 由服务端加载 | — |

向导的推荐：GPU 空闲显存足够时（Apple Silicon 除外，它更适合 llama.cpp）推荐“本机直接运行 · transformers”，否则推荐“本机直接运行 · llama.cpp”；选“本机常驻服务”时，有满足条件的 GPU 推荐 vLLM，否则推荐 llama-server。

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

模型仓库 [zjunlp/HumanTalk](https://huggingface.co/zjunlp/HumanTalk) 中，根目录是 bf16 合并权重（`model-0000*-of-00007.safetensors` 等），另有上表四个 GGUF，以及只含 LoRA 的 `lora/` 目录（262 MB，配合 `google/gemma-4-12B-it` 使用，见下文 [Python](#python)）。

## 安装

```bash
git clone https://github.com/zjunlp/HumanTalk.git
cd HumanTalk
pip install -e .
humantalk install
```

`humantalk install` 是安装向导。启动时先显示 HumanTalk 字符标识，然后分七步（0–6）：

0. **选择语言 / Choose language**：中文或 English，默认按已保存的设置或系统语言预选。选择会立即写进设置文件（`lang` 字段），此后所有命令（包括帮助信息和报错）都使用这种语言；非交互安装用 `--lang zh|en`。
1. **扫描设备**：系统、内存、GPU（NVIDIA 或 AMD）和空闲显存、模型缓存所在磁盘的剩余空间，以及已经装好的 transformers、llama-server、Ollama、Claude Code、Codex。
2. **选择运行方式**：依次选择部署方式（本机直接运行 / 本机常驻服务 / 连接已有服务）、推理引擎，用到 GGUF 时再选模型文件。向导按上一节的规则标出推荐项。
3. **安装依赖**：transformers 用 pip 安装到当前 Python 环境；llama.cpp 在 macOS 上用 Homebrew、Windows 上用 winget，其他情况从 GitHub 下载官方预编译包到 `~/.cache/humantalk/llama.cpp/`；选 Ollama 时安装 Ollama 本身：macOS 可用 Homebrew，Windows 可用 winget，Linux 可用官方安装脚本（需要 sudo）；各平台都可以从 GitHub 下载免安装版到 `~/.cache/humantalk/ollama/`（不需要管理员权限，Linux 版需要系统里有 `zstd` 解压），也可以指定已安装的 ollama 路径。每条命令执行前都会先确认。需要用 pip 安装（transformers 依赖、vLLM）时，向导会先测试网络，询问用官方 PyPI，还是清华大学、阿里云、腾讯云、华为云的国内镜像（推荐响应最快的那个）；已经给 pip 配置过源（`PIP_INDEX_URL` 或 `pip config`）时，默认保持现有设置。非交互安装用 `--pypi official|tuna|aliyun|tencent|huawei` 指定。装好后向导会找到 `llama-server` 并记下它的完整路径，所以 Windows 上用 winget 安装后不需要重开终端、也不需要手动改环境变量；仍然找不到时，可以改从 GitHub 下载，或手动指定路径。
4. **下载模型**：选择从 Hugging Face 主站下载、从 HF Mirror 镜像下载，还是使用已经下载好的文件（给出目录或 `.gguf` 文件路径）。向导会先测试到两个下载源的网络，推荐连得上、更快的那个；下载时再选保存目录（默认 `~/.cache/humantalk/models/HumanTalk`，会检查磁盘空间）。只下载所选运行方式需要的文件：transformers 和 vLLM 用 safetensors 权重（约 23.4 GB），llama.cpp 和 Ollama 只下所选的那一个 GGUF。网络中断会自动重试并接着下载；中途退出后，下次运行会从断点继续。模型已经在保存目录里时直接跳过。

   **模型的位置（下载目录或你给出的本地路径）会写进设置**，之后推理直接从这里加载，不再联网下载。设置保存在 `~/.config/humantalk/config.json`（Windows 为 `%APPDATA%\humantalk\config.json`），`humantalk polish` 默认使用它，命令行参数仍可覆盖。
5. **自检**：选“部署本地服务”时先在后台启动服务；选 Ollama 时，Ollama 服务没有运行就先在后台启动 `ollama serve`（也可以选择自己启动），再注册 `humantalk` 模型（Ollama 会把模型复制一份到它自己的目录）；然后润色一句测试文本。
6. **接入 Claude Code / Codex**：检测到 `~/.claude` 或 `~/.codex` 时询问是否安装 Skill。

交互方式：向导以全屏方式运行，每一步单独一屏，顶部保留 HumanTalk 标识和步骤进度；结束后恢复原来的终端内容，并在其中打印安装结果。用 ↑↓ 选择、回车确认，数字键可直接跳到对应选项；按 ← 返回上一题（同一步内回到前一题，在一步的第一题回到上一步，屏幕上对应的内容会一并清除）；“是/否”问题也可直接按 y / n；Ctrl+C 或 Esc 随时退出。文本输入框中 ← 用于移动光标。终端不支持时（如输出被重定向、很旧的 Windows 控制台）自动改成输入编号，设置环境变量 `HUMANTALK_PLAIN=1` 也可以强制使用编号方式，`NO_COLOR=1` 关闭颜色。

第 3 步（安装依赖）、第 4 步（下载模型）或第 5 步（自检）失败时，向导停在这一步，不会继续往下走，并让你选择：重试这一步、回到第 2 步换一种运行方式（刚才失败的方式会标出来），或者退出。用 `--yes` 运行时没有人可以回答，向导会直接停下，不再自检，也不安装 Skill。

退出码：`0` 安装完成；`1` 停在了安装依赖、下载模型或自检这一步（屏幕上会写明下一步怎么做）；`130` 中途退出。

智能体或脚本可以用非交互方式运行，未指定的问题都取推荐答案：

```bash
humantalk install --yes                                          # 全部采用推荐
humantalk install --yes --backend llamacpp --quant Q8_0 --agent none
humantalk install --yes --backend server --server-url http://127.0.0.1:8000/v1
humantalk install --dry-run                                      # 只演示，不执行、不保存
```

`humantalk doctor` 可以随时查看本机的运行环境和已保存的设置。

### 手动安装

**GPU（transformers；NVIDIA CUDA 或 AMD ROCm）**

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

模型在安装向导的第 4 步下载（见上文），也可以用参数直接指定，适合智能体或脚本：

```bash
humantalk install --yes --source mirror                          # 从 HF Mirror 下载（国内网络推荐）
humantalk install --yes --source hf --model-dir /data/models/ht  # 从主站下载到指定目录
humantalk install --yes --model-path /path/to/HumanTalk-model    # 使用已经下载好的目录
humantalk install --yes --backend llamacpp --model-path ./humantalk-12b-Q8_0.gguf   # 或一个 GGUF 文件
```

设置了环境变量 `HF_ENDPOINT` 时，向导会把它列为下载源并默认选中。

模型的位置记在设置文件 `~/.config/humantalk/config.json` 的 `repo` 字段（直接给出 GGUF 文件时还有 `gguf` 字段），例如：

```json
{"backend": "transformers", "repo": "/path/to/HumanTalk-model"}
```

transformers 和 vLLM 读取目录里的 safetensors 和分词器；llama.cpp 使用目录里与 `--quant` 对应的 `humantalk-12b-<quant>.gguf`（或 `gguf` 字段指向的文件）。单次运行可以用 `--repo <目录>` 临时换一份模型。

没有运行安装向导、直接使用 `humantalk polish` 时，模型会在第一次运行时从 Hugging Face 下载到它的缓存目录（`~/.cache/huggingface`，可用 `HF_HOME` 修改）；这时可以在命令前加 `HF_ENDPOINT=https://hf-mirror.com` 改从镜像下载。

## 命令行

只输入 `humantalk`（或 `humantalk --help`）会显示命令总览：当前的安装状态、每条命令的中英文说明和常用示例；某条命令的全部选项用 `humantalk <命令> --help` 查看。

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
| `--repo` | Hugging Face 上的模型仓库，或存放发布版模型文件的本地目录；默认用设置中的 `repo`，没有时为 `zjunlp/HumanTalk` |
| `--llama-server` | `llama-server` 的路径，也可以设置环境变量 `HUMANTALK_LLAMA_SERVER` |
| `--server-url`、`--model` | 连接已有的 OpenAI 兼容服务及其模型名；需要鉴权时设置环境变量 `HUMANTALK_API_KEY` |
| `--max-chars` | 超过该字数的文稿按段落切分后逐段润色，默认 6000 |
| `--no-split` | 不切分，整篇一次处理（无论多长） |
| `--no-retry` | 不重写坏块（见下文） |
| `--json` | 输出 JSON 统计；未指定 `-o` 时，润色结果放在 JSON 的 `text` 字段 |
| `-q, --quiet` | 不打印进度 |

输入和输出都是 UTF-8 文本，支持 Markdown。失败时退出码非 0，标准错误中有以 `[humantalk]` 开头的说明（中文界面为 `[humantalk] 错误：…`，英文界面为 `[humantalk] error: …`）。

### 接入 Claude Code / Codex

```bash
humantalk install --skill                        # 仅安装 Skill（不运行安装向导），装到本机已有的 Claude Code（~/.claude）和 Codex（~/.codex）
humantalk install --skill claude                 # 只装 Claude Code；codex 只装 Codex，all 两个都装
humantalk install --skill --skill-dir ./skills   # 装到指定的 skills 目录（Skill 放在 ./skills/humantalk）
humantalk install --skill --uninstall            # 卸载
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

## 浏览器界面

```bash
humantalk polish                               # 在终端中不带参数：启动本机服务并打开浏览器，默认 http://127.0.0.1:7860
humantalk polish --backend llamacpp --quant Q8_0
humantalk polish --server-url http://127.0.0.1:8000/v1 --no-browser
```

启动按顺序进行：设置里用的是本地服务（`humantalk serve`）而它没在运行时，先把服务启动好；然后在终端里加载模型（显示进度和用时）；模型就绪后才打开端口和浏览器，所以页面一出现就能直接使用。模型加载失败时直接在终端报错退出，不会打开一个用不了的页面。模型只加载一次。润色走的是与 `humantalk polish` 相同的代码：同样的长文切分、坏块重写和检查，输出边生成边显示。完成后原稿一侧用红色删除线标出删去的文字，结果一侧用荧光笔标出新写的文字，可以复制或下载为 .md。生成途中可以点“停止”。

- **分片开关**：打开时（默认），超过 `--max-chars`（默认 6,000）字的原稿在段落处切开，逐片润色，不限总长；关闭时整篇一次润色，最多 `--max-chars` 字，与命令行的 `--no-split` 对应。
- **导入**：支持 .docx、PDF、.txt、.md。.docx 和 PDF 只取文字，并清理多余的空格和换行；从 PDF 中提取或复制的文字常含外观相同、编码不同的异体字符（如把“文”编码成康熙部首“⽂”U+2F42），导入、粘贴以及命令行润色时都会自动替换为常规字符，并提示替换了多少处；PDF 需要先 `pip install pypdf`，扫描版 PDF 读不出文字。
- **润色记录**：每次完成的原稿、结果和统计保存在 `~/.cache/humantalk/preview-history.json`（随 `HUMANTALK_CACHE` 改变），最多保留最近 200 条，可以在页面下方打开、复制、删除或清空。加 `--no-history` 时只保存在内存里，停止服务后清除。
- **一次一篇**：同一时间只润色一篇；在另一个标签页再提交会提示等待。

| 参数 | 说明 |
| --- | --- |
| `--backend`、`--quant`、`--gguf`、`--llama-server`、`--server-url`、`--model`、`--max-chars`、`--no-retry` | 与 `humantalk polish` 相同 |
| `--host` | 监听地址，默认 `127.0.0.1`，只有本机能打开。改成 `0.0.0.0` 会让局域网内的其他设备也能访问，稿件会经过网络，请只在可信网络中使用 |
| `--port` | 端口，默认 7860；被占用时自动换用下一个空闲端口，并在终端提示 |
| `--no-browser` | 不自动打开浏览器，只在终端打印地址 |
| `--no-history` | 润色记录只保存在内存里 |

按 Ctrl+C（或关闭终端）停止服务，llama.cpp 后端启动的 `llama-server` 会一起退出；由浏览器界面启动的本地服务（vLLM / llama-server）会继续在后台运行，供 `humantalk polish` 使用，用 `humantalk serve --stop` 停止。在远程服务器上运行时，没有桌面环境不会自动打开浏览器，可以用 SSH 端口转发在自己电脑上访问：`ssh -L 7860:127.0.0.1:7860 <服务器>`，再打开 `http://127.0.0.1:7860`。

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

repo = "zjunlp/HumanTalk"
tok = AutoTokenizer.from_pretrained(repo)
model = Gemma4UnifiedForConditionalGeneration.from_pretrained(repo, dtype=torch.bfloat16, device_map="auto")

draft = "……待润色的中文……"
messages = [{"role": "user", "content": draft}]
inputs = tok.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt", return_dict=True).to(model.device)
out = model.generate(**inputs, max_new_tokens=4096)  # generation_config 默认贪心解码
print(tok.decode(out[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True))
```

只用 LoRA：先加载 `google/gemma-4-12B-it`，再 `PeftModel.from_pretrained(model, "zjunlp/HumanTalk", subfolder="lora")`。要用本仓库的分词器（`AutoTokenizer.from_pretrained("zjunlp/HumanTalk")`），它的对话模板内置了系统提示词；基模的分词器没有，需要自己在 messages 里加上 `humantalk/prompt.py` 中的系统提示词。

## 部署为服务

需要连续处理多篇文稿，或让多个程序、智能体共用一个模型时，可以部署成 OpenAI 兼容服务，避免每次重新加载模型。

**一键部署（`humantalk serve`）**

在终端中直接运行 `humantalk serve`，会进入服务控制台：上方显示服务状态（是否运行、引擎、地址、模型、进程与运行时长、日志位置），下方可选择启动、停止、重启服务或查看日志，不需要记忆参数。退出控制台后，服务继续在后台运行。

脚本和智能体可以使用以下参数，不进入控制台：

```bash
humantalk serve --start    # 在后台启动，就绪后返回；关闭终端后仍会继续运行
humantalk serve --status   # 查看状态
humantalk serve --stop     # 停止
humantalk serve --restart  # 重新启动
```

非交互环境（输出被重定向等）中不带参数运行 `humantalk serve`，与 `--start` 相同。

- 引擎：Linux 上有一张空闲显存约 30 GB 的 GPU 时用 vLLM（bf16 权重，自动选空闲显存最多的卡，也可以用 `--gpu` 指定），否则用 llama-server（GGUF，`--quant` 选择）。可以用 `--engine vllm|llamacpp` 指定。
- 服务运行期间，`humantalk polish`（包括浏览器界面）会自动使用它，一句话不到 1 秒；不需要加 `--server-url`。
- 默认只监听 127.0.0.1，端口默认 8000（vLLM）或 8080（llama-server），被占用时自动顺延；日志在 `~/.cache/humantalk/serve.log`。
- 服务不会随开机自动启动，重启电脑后可在 `humantalk serve` 控制台中重新启动。
- 安装向导里选“部署本地服务”会完成同样的事：安装引擎、启动服务、保存设置，再用服务跑自检。vLLM 会装进独立的虚拟环境 `~/.cache/humantalk/vllm-venv`（有 uv 时用 uv），不改动当前 Python 环境里的 torch 和 transformers。本机已经装有 vLLM 时，向导会检查版本，可以直接用它（也可以用 `--vllm <路径>` 指定）。与新版 transformers 装在同一环境的旧版 vLLM 常常启动失败，这时选择装一份独立的 vLLM。

下面是手动部署的命令。

**调用约定**：模型的对话模板内置了训练时的系统提示词，请求中没有 system 消息时自动使用，所以**只需把原文作为用户消息发送**，不要加“请润色以下内容”之类的说明。HumanTalk 训练和评测时都用贪心解码；vLLM 和 llama-server 默认如此，其他客户端（如 LM Studio）请显式设置 `temperature=0`。

**vLLM**

```bash
vllm serve zjunlp/HumanTalk --served-model-name humantalk --max-model-len 16384 \
  --limit-mm-per-prompt '{"image":0,"audio":0,"video":0}'
```

**llama.cpp**

```bash
llama-server -hf zjunlp/HumanTalk:Q4_K_M --jinja -c 16384 --port 8080
```

HumanTalk 训练时不开思考模式。GGUF 内置的对话模板已固定关闭思考，不需要额外参数；如果换用基模自带的模板，需要加 `--chat-template-kwargs '{"enable_thinking":false}'`，否则模型会先输出一段思考过程。

**Ollama**（已用 Ollama 0.40.21 实测）

`humantalk install --backend ollama` 会自动完成下面的全部步骤：没装 Ollama 时先安装，下载 GGUF，启动 Ollama 服务，用正确的 Modelfile 注册 `humantalk` 模型并自检。手动配置时注意两点：

- Ollama 用内置的 gemma4 渲染器拼接提示，不使用 GGUF 自带的对话模板。必须使用仓库提供的 [Modelfile](../integrations/ollama/Modelfile) 补上系统提示词，否则模型会像聊天助手一样解释原文、给出多个版本，而不是润色。
- 这个渲染器默认开启思考，每次请求都要关闭，否则模型会先输出几百个 token 的英文思考，速度慢，结果也不是训练时的设置。

```bash
hf download zjunlp/HumanTalk humantalk-12b-Q4_K_M.gguf --local-dir integrations/ollama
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
| `no usable inference backend found` | 既没有足够空闲显存的 GPU，也找不到 `llama-server` | 运行 `humantalk install`；或按[手动安装](#手动安装)装好 transformers 依赖或 llama.cpp；或用 `--server-url` |
| `llama-server not found` | llama.cpp 未安装或不在 PATH | 运行 `humantalk install`；或安装 llama.cpp 后用 `--llama-server <路径>` / 环境变量 `HUMANTALK_LLAMA_SERVER` 指定 |
| 下载很慢、超时、连接失败 | 网络访问 Hugging Face 受限 | 重新运行 `humantalk install`，下载源选 HF Mirror（或加 `--source mirror`）；已下载的部分会接着下 |
| `llama-server failed to start` 且日志里有 model loading error | 模型文件下载不完整或损坏 | 删除 llama.cpp 缓存中的该文件后重新运行；日志在 `~/.cache/humantalk/llama-server.log` |
| `the transformers backend needs extra dependencies`，或找不到 `Gemma4UnifiedForConditionalGeneration` | 未安装依赖，或 transformers 版本低于 5.23 | `pip install -e '.[transformers]'`；必要时 `pip install -U 'transformers>=5.23'` |
| CUDA out of memory | 空闲显存不足（共享 GPU 上常被其他进程占用） | 用 `CUDA_VISIBLE_DEVICES` 指定空闲的卡，或改用 `--backend llamacpp` |
| 输出为空，或先输出一段英文分析 | 运行时打开了思考模式（例如用了基模自带的模板） | 使用本仓库的模型文件和分词器；自己起 llama-server 时加 `--chat-template-kwargs '{"enable_thinking":false}'` |
| Ollama 先输出大段英文思考、速度很慢，或正文为空 | Ollama 默认开启思考 | 见上文 Ollama 部分的关闭方法；或改用 `humantalk --server-url` 调用 |
| 模型在解释、总结原文，而不是润色 | 系统提示词丢失：Ollama 没用仓库的 Modelfile，或用了基模的分词器 / 模板 | Ollama 用仓库的 Modelfile 重新 `ollama create`；transformers 使用 `zjunlp/HumanTalk` 的分词器 |
| `the output hit the length limit` | 单段过长，生成达到上限 | 调小 `--max-chars`（如 3000）后重试 |
| 警告 `chunk(s) kept their original text` | 某段两次输出都不合格 | 用 `--json` 查看该段的 `problems`；可调小 `--max-chars` 重试，或保留原文交付 |
| 速度很慢 | 纯 CPU 运行 12B 模型本身较慢（见[速度](#速度)） | 有 GPU 时用 transformers；连续处理多篇时运行 `humantalk serve` |
| “本地服务未运行” / `the local HumanTalk service is not running` | 安装时选了“部署本地服务”，但服务已停止（例如重启过电脑） | 运行 `humantalk serve`，在控制台中选择“启动服务” |
| `humantalk serve` 报“服务在启动过程中退出” | 引擎没能加载模型，常见原因是显存不足或 vLLM 与 transformers 版本不兼容 | 看报错那一行和 `~/.cache/humantalk/serve.log`；用 `--gpu` 换一张空闲的卡，或重新运行 `humantalk install` 选择装一份独立的 vLLM |
| 浏览器界面（`humantalk polish`）打不开 | 在远程服务器上运行，或端口被占用后换了端口 | 看终端打印的实际地址；远程服务器用 `ssh -L <端口>:127.0.0.1:<端口> <服务器>` 转发 |
| 输出质量明显不如预期 | 使用了 Q4_K_M | 内存允许时改用 `--quant Q8_0` 或 `Q6_K` |
