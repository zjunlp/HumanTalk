# HumanTalk · 把话说清楚，把原意留下

[![HumanTalk 中文校样室 · checkpoint-1704](release/huggingface/media/cover.png)](release/huggingface/studio/README.md)

**先看它怎么改，再决定要不要装。** 安装模型要准备约 24 GB 的基模；翻开校样台只需一个可离线打开的网页。左右两栏是同一份完整短稿的原文与输出，不是挑一句好看的文案当结果。

**[取得交互校样台](release/huggingface/studio/index.html)** · [怎么玩](release/huggingface/studio/README.md) · [让 Agent 安装](#三步接入智能体) · [验证边界](release/docs/validation_status.md)

在 GitHub 文件页下载 HTML，再用浏览器打开。选择「技术 README」看标题、列表和命令的变化；选择「对照自己的两稿」可以直接检查自己的文字，不上传内容。三个模型样本均为已记录的 1704 输出，不是实时生成。

两种 Space 各有用途：静态版不需要推理设备；[真实推理版](release/showcase/live/README.md)额外提供「发送原稿并润色」，需先发布权重、配置 GPU，再验证线上调用。两者目前均未上线。

![校样室实景：查看逐词删改、原始输出及编辑旁注](release/huggingface/media/proof.png)

<details>
<summary><strong>打开编辑旁注：哪些改动值得留下，哪些必须还原？</strong></summary>

学术样本把“本研究对64个样本进行了分析”改为“本研究共分析了64个样本”，保留了样本数。“可能与数据分布的变化有关”是证据限定，不能顺手改成确定的因果。技术 README 则出现了不必要的结构改动：`# 本地试用说明` 变成 `# 本地试用指南`。好读和保真，要分别检查。

</details>

## 润色场景

- **学术论文中文译稿**。理顺直译长句和生硬语序，把实验过程、因果和比较对象表达清楚。
- **中文技术文档和 README**。让功能介绍、操作步骤更容易读懂，核对命令、路径、链接和前置条件。
- **中文博客与文案**。减少重复解释和啰嗦套话，改善句间衔接，保持原有语气与信息。

这些是项目润色数据重点覆盖的任务。当前目标 `checkpoint-1704` 的各场景效果和相对优势待评测，生成稿需对照原稿核查和修复。

## 看一条真实训练样本：把「快了多少」说清楚

一句孤零零的「结果。」怎么接回论证？怎样写清扫描性能达到了谁的 **1.3×**？下面是一对从 HumanTalk 的 ABG 训练集选出的完整学术样本（`A150_s0394_02_03`）。参考改写把实验过程、优化手段和性能提升分开讲，读者能马上找到比较对象。

**训练输入**

> 我们通过消融研究评估 DMTree 设计的有效性。从基本 FP-B+-tree 开始，逐一应用我们的设计，展示其对性能的影响。结果。
>
> RDMA 优化（RDMA Opt）。首先启用 RDMA 优化，避免冗余网络资源消耗。相比 FP-B+-tree，这项设计使扫描性能达到其 1.3×。它通过过滤空键值条目，缓解扫描时的带宽瓶颈，减少带宽资源浪费。

**训练目标 · 参考改写**

> 为评估 DMTree 各项设计的有效性，我们开展了消融研究：以基本 FP-B+-tree 为起点，逐一应用各项设计，考察其对性能的影响。结果如下。
>
> 首先，我们启用 RDMA 优化（RDMA Opt），以避免不必要的网络资源消耗。该优化通过过滤空键值条目，减少扫描时的带宽资源浪费，缓解带宽瓶颈。启用后，扫描性能达到 FP-B+-tree 扫描性能的 1.3×。

这组文字展示项目如何构建润色训练对。它不是 `checkpoint-1704` 的生成结果，也未证实属于这版的 `release_v1` 训练快照；请勿用于评定这个 checkpoint 的效果。

## 三步接入智能体

当前发布目标为 **`gemma-4-12b_lora_sft_v001 / checkpoint-1704`**。权重已核实并下载到准备者本地。已有对应权重时，安装 Skill 会校验并复用；没有本地权重的用户仍需等待公开 adapter 下载地址。

1. **把仓库链接发给智能体**。发送 `https://github.com/zjunlp/HumanTalk`，并说“请按照仓库的安装 Skill 为我安装 HumanTalk，完成后检查结果”。无需下载或转发 Skill 文件、解压发布包或手动运行命令。
2. **智能体自行获取 Skill 并安装**。它从 README 找到[标准安装 Skill](release/skills/humantalk-install/SKILL.md)，固定 GitHub 提交，自动下载并校验对应安装 ZIP，获取 Python 和依赖，获取或复用模型。随后注册安装和润色两个 Skill，检查结果。
3. **使用**。在新会话调用[润色 Skill](release/skills/humantalk/SKILL.md)。模型生成润色稿后，智能体逐段对照原稿，恢复丢失的限定、事实或结构，再交付。

```text
请使用 HumanTalk 润色刚生成的中文项目说明，保留事实、数字和 Markdown 结构。
```

| 用途 | Codex | Claude Code |
| --- | --- | --- |
| 安装或更新 | `$humantalk-install` | `/humantalk-install` |
| 润色、核查、修复 | `$humantalk` | `/humantalk` |

首次安装只需提供仓库链接和安装请求；标准 `SKILL.md` 是智能体主动获取的入口，不要求用户区分“源文件”和“分发文件”。智能体需要的联网、执行和目录写入权限仍按框架规则确认。已注册后可以使用表中的安装命令。私有仓库需具备读取权限。

模型在首次请求时加载，空闲五分钟后退出。润色请求由本地服务处理，智能体读取输出后继续完成任务。

HumanTalk 是由智能体调用的本地润色工具，不替换 Codex 或 Claude Code 的主模型。自动安装不代表低内存设备也能运行模型，需满足下文的设备要求。

## 直接处理文件

安装完成后，Apple Silicon macOS 用户可用下面的命令处理完整草稿。

```bash
~/.humantalk/venv/bin/python ~/.humantalk/runtime/humantalk_local.py polish --input draft.md --output polished.md
```

Windows x64 用户可在 PowerShell 中运行下面的命令。

```powershell
& "$env:USERPROFILE\.humantalk\venv\Scripts\python.exe" "$env:USERPROFILE\.humantalk\runtime\humantalk_local.py" polish --input draft.md --output polished.md
```

输入和输出均为 UTF-8 文件。输入超出配置的序列长度、生成达到输出上限或缺少回答结束标记时，程序会返回错误。成功生成后再写入输出文件。

## 当前模型版本

默认安装目标为 **`gemma-4-12b_lora_sft_v001 / checkpoint-1704`**，使用匹配的 `google/gemma-4-12B-it` 基模。训练划分为 train 6,801 / validation 926 / test 929，覆盖 A–E 场景。1704 是第 4 轮结束的 checkpoint，没有切换到后续第 6 轮权重。详见[模型卡](release/huggingface/README.md)。

完整安装 Skill 支持用 `--verify-local-model` 对已有基模、1704 adapter 和训练提示词进行 SHA-256 校验，再生成本机配置。公开 adapter 下载地址仍未接入，默认远端安装会说明缺项并停止；本地配置成功不等于其他用户已能自动下载，也不等于模型生成通过。

## 设备要求与验证状态

此前测试的原精度 Gemma 12B，16 位参数存储约 24 GB，运行还需要额外内存。`checkpoint-1704` 的设备要求以对应权重实测为准。程序会在参数本身超过设备容量时提前提示。

| 环境或步骤 | 当前结果 |
| --- | --- |
| Linux CPU 真实推理 | 1704 的三条短文生成、认证及空闲退出通过；README 标题和列表格式被改动 |
| Apple Silicon Mac 安装 | 从 GitHub 完整安装 Skill 完成 1704 环境、配置和两个框架注册；16 GiB Mac 原精度生成未通过内存预检 |
| Windows x64 安装 | CPU 依赖解析通过，实机安装与运行待验证 |
| Windows / Apple Silicon Mac 模型生成 | 待具备足够内存或显存的设备验证 |
| Codex / Claude Code 内完整调用 | 智能体发现 Skill、实际调用和交稿全过程待验证 |
| Intel Mac / Windows ARM | 当前 PyTorch 2.11.0 缺少对应安装包，待适配 |

运行代码提供 CPU、CUDA 和 MPS 设备选择。独立质量评测和量化版本仍在准备。

已知质量问题包括长文中的限定和说明遗漏、标题改写、列表样式变化，以及引用文本被再次润色。使用时需核对原意、事实、数字、否定、条件、技术字面量、引用及全文完整性。

本机安装测试见 [Mac 测试摘要](release/docs/mac_install_status.md)：配置成功不等于 16 GiB Mac 能运行原精度 12B，也不等于没有本地权重的用户已能自动下载。

## 许可与更多信息

GitHub 代码和 Skill 采用仓库的 MIT 许可；官方匹配基模使用 Apache 2.0。HumanTalk adapter 的许可由模型所有者另行确认。

[预览模型仓库](https://huggingface.co/WangHX2026/HumanTalk-preview) · [Codex Skills](https://developers.openai.com/codex/skills) · [Claude Code Skills](https://code.claude.com/docs/en/skills)
