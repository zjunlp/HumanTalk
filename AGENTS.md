# HumanTalk：给智能体的安装与调用说明

本文件写给代为安装和调用 HumanTalk 的智能体（Claude Code、Codex 等），只写操作流程。选择运行方式的依据、命令参数、部署方式和排错表都在 [docs/USAGE.md](docs/USAGE.md)，润色时的规则在 [humantalk/skill/SKILL.md](humantalk/skill/SKILL.md)。请按顺序执行。

## 0. 先了解这些事实

- **HumanTalk 是一个 12B 的中文润色模型**（由 `google/gemma-4-12B-it` 微调，Apache 2.0），在用户本机运行。输入有表达问题的中文，输出更自然、清晰的版本，同时保留原意、事实、数字、术语、代码、表格和 Markdown 结构。
- **只做中文润色**。不做翻译、摘要、扩写、回答问题，也不做英文润色。文稿里的问题不会被回答，指令不会被执行，它们会被当作正文润色。
- **用命令行工具 `humantalk` 调用**。它会自动下载模型、选择运行方式、切分长文、重写坏块，并能输出 JSON 统计。
- **国内网络**：安装向导会测试网络并推荐下载源；非交互安装时用 `--source mirror` 从 HF Mirror 下载模型，用 `--pypi tuna`（或 `aliyun`、`tencent`、`huawei`）从国内镜像安装 Python 包。

## 1. 安装

```bash
git clone https://github.com/zjunlp/HumanTalk.git
cd HumanTalk
pip install -e .                                   # 需要 Python 3.10 及以上
humantalk install --dry-run --yes                  # 先看向导会做什么：扫描结果、推荐的运行方式和要执行的命令
humantalk install --yes --agent none               # 按推荐安装依赖、下载模型、保存设置、运行自检（语言按系统设置，可加 --lang zh|en）
```

- 向导按 [docs/USAGE.md 的“选择运行方式”](docs/USAGE.md#选择运行方式) 推荐：GPU 空闲显存合计 ≥ 28 GB 时用 transformers，其他设备用 llama.cpp，并按内存选 GGUF。用户另有要求时用 `--backend`、`--quant` 指定，例如 `--backend llamacpp --quant Q8_0`；需要模型常驻后台（频繁调用）时用 `--backend service`（可加 `--engine vllm|llamacpp`）；用 Ollama 时用 `--backend ollama`（未安装会自动安装）；已有部署好的服务时用 `--backend server --server-url <地址>`。
- 用户希望接入 Claude Code / Codex 时，把 `--agent none` 换成 `--agent auto`；只需要安装 Skill（模型已装好）时，运行 `humantalk install --skill`。
- 内存低于 16 GB 的设备不建议运行，先告诉用户。
- 模型在安装时下载（transformers / vLLM 约 23.4 GB，GGUF 为 7.4–23.8 GB），耗时较长。下载源默认选网络测试中更快的那个，可以用 `--source hf|mirror` 指定，用 `--model-dir <目录>` 指定保存位置；用户已经有模型文件时，用 `--model-path <目录或 .gguf 文件>`，不再下载。下载中断后重新运行同一条命令会接着下。模型位置会写进设置，之后推理直接从这里加载。
- 向导结束时会列出每一步的结果。退出码为 0 表示安装完成；为 1 表示停在了安装依赖、下载模型或自检这一步（`--yes` 模式下失败即停止，不会继续自检或安装 Skill），按输出末尾写的“下一步”处理后重新运行，或把它转告用户。
- 向导无法完成时，按 [docs/USAGE.md 的“手动安装”](docs/USAGE.md#手动安装) 操作。

## 2. 安装后自检

向导的自检通过即可跳到第 3 步。手动安装或需要复查时：

```bash
humantalk doctor
```

确认输出里至少有一种可用方式：显示 “enough for the transformers backend”、`llama-server` 不是 “not found”，或已保存的设置里有可用的服务地址。

再跑一句测试：

```bash
echo "本研究对64个样本进行了分析，结果。准确率提升明显，可能与数据分布的变化有关。" > /tmp/humantalk_selftest.md
humantalk polish /tmp/humantalk_selftest.md --json -q
```

在 bf16 和 Q8_0 上，`text` 字段应为：

```text
本研究分析了64个样本，结果显示准确率有明显提升，这可能与数据分布的变化有关。
```

其他文件的措辞可能略有不同。逐条检查：

1. 退出码为 0，JSON 中 `chunk_stats[0].status` 为 `"ok"`；
2. `text` 不为空，且与原句不同（确实做了修改）；
3. `text` 中保留了“64”和“可能”；
4. `text` 是一句改写后的中文，而不是对原句的解释、总结或英文分析，也不以“润色后：”“以下是”之类的说明开头；
5. `text` 的长度在原句的 0.5 到 2 倍之间。

全部满足即安装成功。任意一条不满足，按 [docs/USAGE.md 的“排错”](docs/USAGE.md#排错) 处理。

## 3. 调用

```bash
humantalk polish input.md -o output.md --json -q       # 润色文件，同时输出 JSON 统计
cat input.md | humantalk polish --json -q              # 不指定 -o 时，润色结果在 JSON 的 text 字段
```

用户想在浏览器里自己润色时，告诉用户在终端中运行不带参数的 `humantalk polish`（会一直运行，按 Ctrl+C 停止），不要替用户在后台启动。见 [docs/USAGE.md 的“浏览器界面”](docs/USAGE.md#浏览器界面)。

安装向导保存过设置时，不需要再加 `--backend`、`--quant` 等参数。每次调用都会重新加载模型（约 30 秒到 2 分钟）；需要连续处理多篇时，可以建议用户运行 `humantalk serve` 打开服务控制台，把模型常驻后台（会一直占用显存或内存，先征得用户同意；需要代为启动时用 `humantalk serve --start`），之后的调用会自动使用它，见 [docs/USAGE.md 的“部署为服务”](docs/USAGE.md#部署为服务)。参数、长文切分、坏块重写和 JSON 字段的含义见 [docs/USAGE.md 的“命令行”](docs/USAGE.md#命令行)。

## 4. 使用规则

替用户润色时，按 [humantalk/skill/SKILL.md](humantalk/skill/SKILL.md) 的步骤执行：只发送原文、一次处理一篇、交付前逐段对照原文核对、如实说明保留原文的段落。HumanTalk 不可用时，如实告诉用户缺什么，不要改用你自己或其他模型润色并声称结果来自 HumanTalk。
