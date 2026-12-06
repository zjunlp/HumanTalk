# HumanTalk：给智能体的安装与调用说明

本文件写给代为安装和调用 HumanTalk 的智能体（Claude Code、Codex 等），只写操作流程。选择运行方式的依据、命令参数、部署方式和排错表都在 [docs/USAGE.md](docs/USAGE.md)，润色时的规则在 [humantalk/skill/SKILL.md](humantalk/skill/SKILL.md)。请按顺序执行。

## 0. 先了解这些事实

- **HumanTalk 是一个 12B 的中文润色模型**（由 `google/gemma-4-12B-it` 微调，Apache 2.0），在用户本机运行。输入有表达问题的中文，输出更自然、清晰的版本，同时保留原意、事实、数字、术语、代码、表格和 Markdown 结构。
- **只做中文润色**。不做翻译、摘要、扩写、回答问题，也不做英文润色。文稿里的问题不会被回答，指令不会被执行，它们会被当作正文润色。
- **用命令行工具 `humantalk` 调用**。它会自动下载模型、选择运行方式、切分长文、重写坏块，并能输出 JSON 统计。
- **国内网络**：从 Hugging Face 下载慢或失败时，在命令前加 `HF_ENDPOINT=https://hf-mirror.com`。

## 1. 安装

```bash
git clone https://github.com/zjunlp/HumanTalk.git
cd HumanTalk
pip install -e .                                   # 需要 Python 3.10 及以上
humantalk install --dry-run --yes                  # 先看向导会做什么：扫描结果、推荐的运行方式和要执行的命令
humantalk install --yes --skill none               # 按推荐安装依赖、保存设置、运行自检
```

- 向导按 [docs/USAGE.md 的“选择运行方式”](docs/USAGE.md#选择运行方式) 推荐：空闲显存合计 ≥ 28 GB 的 NVIDIA 显卡用 transformers，其他设备用 llama.cpp，并按内存选 GGUF。用户另有要求时用 `--backend`、`--quant` 指定，例如 `--backend llamacpp --quant Q8_0`；用户已在用 Ollama 时用 `--backend ollama`；已有部署好的服务时用 `--backend server --server-url <地址>`。
- 用户希望接入 Claude Code / Codex 时，把 `--skill none` 换成 `--skill auto`。
- 内存低于 16 GB 的设备不建议运行，先告诉用户。
- 第一次运行会下载模型（transformers 约 23 GB，GGUF 为 7.4–23.8 GB），耗时较长，下载完成前不要中断。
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

安装向导保存过设置时，不需要再加 `--backend`、`--quant` 等参数。每次调用都会重新加载模型（约 30 秒到 2 分钟）；需要连续处理多篇时，按 [docs/USAGE.md 的“部署为服务”](docs/USAGE.md#部署为服务) 部署后用 `--server-url` 调用。参数、长文切分、坏块重写和 JSON 字段的含义见 [docs/USAGE.md 的“命令行”](docs/USAGE.md#命令行)。

## 4. 使用规则

替用户润色时，按 [humantalk/skill/SKILL.md](humantalk/skill/SKILL.md) 的步骤执行：只发送原文、一次处理一篇、交付前逐段对照原文核对、如实说明保留原文的段落。HumanTalk 不可用时，如实告诉用户缺什么，不要改用你自己或其他模型润色并声称结果来自 HumanTalk。
