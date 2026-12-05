---
language:
  - zh
base_model: google/gemma-4-12B-it
base_model_relation: adapter
pipeline_tag: text-generation
library_name: peft
tags:
  - humantalk
  - chinese-naturalization
---

# HumanTalk · 中文校样室 / Gemma 4 12B LoRA

[![HumanTalk 校样室：把话说清楚，把原意留下](media/cover.png)](studio/index.html)

**这是一枚编辑中文草稿的 LoRA，不是完整的 12B 基模。** 给它意思基本正确、但表达生硬的中文；拿回一份候选改稿，再对照原文核查事实、限定和结构。比如，把“对64个样本进行了分析”收紧为“共分析了64个样本”，不等于可以把“可能”改成“证明”。

**[取得交互校样台 · 无需权重](studio/index.html)** · [匹配的官方基模](https://huggingface.co/google/gemma-4-12B-it/tree/43c9d014b231474fa7212dbb48a762566c2b255d) · [Agent 安装入口](https://github.com/zjunlp/HumanTalk)

在文件页下载 HTML，用浏览器打开。切换学术译稿、技术 README、Skill 说明，逐词对照真实输出；也可粘贴自己的两版文本核查，不离开浏览器。这是**样本回放和稿件对照**，不托管在线推理；独立 Space 尚未上线。

需让访客提交新稿时，可参考独立的 [GPU 试写版 Space 源码与条件](https://github.com/zjunlp/HumanTalk/tree/main/release/showcase/live)。该版本调用真实 adapter，需另行配置算力和已发布权重；当前没有可访问的线上试写地址。

![交互校样台实景：原稿与 checkpoint-1704 输出，红色删除，绿色新增](media/proof.png)

<details>
<summary><strong>翻看技术 README 的校样：哪一处不能直接交付？</strong></summary>

**原稿节选**　`## 使用方法` → **模型原样输出**　`## 使用步骤`。命令和链接仍在，无序列表却变成了编号列表。模型能让正文更顺，但保留 Markdown 层级不等于保留标题原文和列表样式。原稿如要求不改结构，就应把这些地方还原。

</details>

如需查看训练参考改写，而非模型回放，请看[项目说明中的训练对](https://github.com/zjunlp/HumanTalk/blob/main/release/docs/github_readme.md)。

本次发布目标为 **`gemma-4-12b_lora_sft_v001 / checkpoint-1704`**。对应 LoRA 已校验。下载时请以本仓库文件页实际提供的文件为准；GitHub 安装器的默认远端下载入口尚未接入。

## 模型与训练信息

| 项目 | 当前状态 |
| --- | --- |
| 选定 checkpoint | `checkpoint-1704` |
| 完整模型名 | `gemma-4-12b_lora_sft_v001` |
| 基模及固定 revision | `google/gemma-4-12B-it`，`43c9d014b231474fa7212dbb48a762566c2b255d` |
| 训练快照 | `release_v1`，train 6,801 / validation 926 / test 929，A–E 短文与长文 |
| 训练参数 | 选定第 4 轮；学习率 `1e-4`，有效 batch 16，LoRA r16 / alpha32 / dropout0.05，最大序列长度 12,288 |
| 权重格式与哈希 | LoRA，262,373,216 字节；权重 SHA-256 为 `7c3d1fcc0a290d80de294388590dfd07aa233f178a629ee3b62d97b5511b59e8` |
| 预览权重仓库 | [WangHX2026/HumanTalk-preview](https://huggingface.co/WangHX2026/HumanTalk-preview)；文件可用后可手动下载 |
| 分词器与提示词 | 匹配基模词表及训练系统指令、模板已核对；三条单文档输入的 token 序列与第 4 轮导出分词器一致，不代表批处理配置等价 |

## 发布文件

模型包包含 LoRA 权重 `adapter_model.safetensors`、`adapter_config.json`、`model_manifest.json`，以及训练配套的 `system.txt`、`chat_template.jinja`。本地运行使用 `inference.py`、`runtime/humantalk_local.py`、`inference_config.json` 和 `requirements.txt`。随包另附本模型卡、两张展示图和可离线打开的 `studio/index.html`。没有训练集正文、优化器状态或基模权重；演示中的三份合成短稿是功能测试样本。

发布用 `adapter_config.json` 将训练服务器的内部基模路径替换为 `google/gemma-4-12B-it`，并固定上述基模 revision；LoRA 权重本身不改动。发布清单记录发布配置的 SHA-256，原始训练配置及其校验记录另行保留。基模和分词器由安装器从官方仓库下载，不能只下载 adapter 就运行模型。

## 从模型包本地运行

模型文件发布且下载权限可用后，用 Python 3.12 创建隔离环境，再按下面的步骤运行。基模下载约需 24 GB 磁盘空间；运行还需额外的内存或显存。以下示例使用 Bash；Windows PowerShell 激活环境时用 `./.venv/Scripts/Activate.ps1`。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install 'huggingface-hub>=1.0,<2'
hf download WangHX2026/HumanTalk-preview --local-dir humantalk-preview
cd humantalk-preview
python -m pip install -r requirements.txt
hf download google/gemma-4-12B-it --revision 43c9d014b231474fa7212dbb48a762566c2b255d --local-dir base_model
python inference.py --input draft.md --output polished.md
```

将你的 UTF-8 草稿放在 `draft.md`。已有同一基模时，可以把 `inference_config.json` 的 `model.base_model` 指向现有目录，无需重复下载。运行脚本直接在本机加载模型，不启动服务或上传正文；请对照原稿检查输出。

## 智能体接入

1. 将 `https://github.com/zjunlp/HumanTalk` 发给 Codex 或 Claude Code，并要求按仓库安装 Skill 安装 HumanTalk。
2. 智能体读取[标准安装 Skill](https://github.com/zjunlp/HumanTalk/blob/main/release/skills/humantalk-install/SKILL.md)，从同一 GitHub 提交获取并校验安装程序，用匹配的本地权重准备环境，再注册两个 Skill。当前默认远端下载仍未启用。
3. 安装检查通过后新开会话，调用[润色 Skill](https://github.com/zjunlp/HumanTalk/blob/main/release/skills/humantalk/SKILL.md)。智能体取得模型输出后，对照完整原稿核查并修复偏差，再交付。

自动安装仍需用户按框架规则授权联网、执行及目录写入。HumanTalk 作为本地润色工具接入，不替换框架的主模型。安装 Skill 会对本地模型进行哈希校验，不能只凭 checkpoint 目录名认定来源正确。原精度模型不能在 16 GiB Mac 上安全生成，即使依赖安装和配置已经完成。

macOS 安装后的完整文件润色示例为

```bash
~/.humantalk/venv/bin/python ~/.humantalk/runtime/humantalk_local.py polish --input draft.md --output polished.md
```

Windows 使用安装环境的 `venv\Scripts\python.exe`。Codex 可显式调用 `$humantalk`，Claude Code 可显式调用 `/humantalk`，例如要求使用 HumanTalk 润色刚生成的中文说明。

调用工具读取完整输入，按配置的序列预算生成结果，遇到输出预算耗尽时返回明确错误。源稿可保留用于调整配置后的重试。

## 验证与设备要求

`checkpoint-1704` 已在服务器 Linux CPU 上完成三条短文真实生成，认证与空闲退出通过；README 标题及列表样式被改动。Windows/macOS 模型生成、完整长文保真度及正式评测仍待完成。交付前要核查全文，恢复原稿中的信息，并标出不能确认的内容。

三条短文功能性结果不等于完整保真通过，也不等于 Codex / Claude Code 内的完整生成与交稿流程通过。详见[验证状态](https://github.com/zjunlp/HumanTalk/blob/main/release/docs/validation_status.md)。

模型生成的润色稿应核对数字、否定、条件、专业术语、代码、路径、链接和完整正文。长文评估遵循完整文档处理约定。

## 许可

匹配基模使用 Apache 2.0，运行代码随附 MIT 许可 `LICENSE-CODE`。HumanTalk adapter 的许可由模型所有者另行确认，不自动沿用基模或代码许可。
