# HumanTalk 本地发布准备包

本目录包含 GitHub README、Hugging Face 模型卡、两个 Skill 和 Windows/macOS 安装程序。发布目标为 **`gemma-4-12b_lora_sft_v001 / checkpoint-1704`**。对应权重、基模和训练提示词已核实，安装 Skill 支持校验复用本地文件；公开 adapter 下载地址仍待接入。

**用户入口：把 GitHub 仓库链接和安装请求发给 Codex 或 Claude Code → 智能体自行获取标准安装 Skill、下载安装程序并配置模型 → 使用润色 Skill。** 用户不需要先下载 Skill 文件、发布包或执行安装命令。

## 先阅读这些文件

- [交互校样室](huggingface/studio/README.md)可直接下载 HTML 浏览三份 1704 真实改写、核查自己的两稿并切换训练集图表。页面不调用在线模型，尚未发布。展示数据、重建与验收方式见[维护说明](showcase/README.md)。
- [服务器模型与训练时间](docs/server_models.md)汇总 10 个已训练版本和实际保存的 checkpoint。
- [GitHub README 草稿](docs/github_readme.md)说明项目定位、本地使用和智能体接入。
- [Hugging Face 模型卡草稿](huggingface/README.md)记录 `checkpoint-1704` 的待核实信息与使用限制。
- [标准安装 Skill](skills/humantalk-install/SKILL.md)是智能体从仓库获取并执行的入口，用户只需发送仓库链接。
- [安装程序清单](dist/humantalk-install.json)记录安装 ZIP 的哈希，供智能体自动下载和校验，不要求用户处理内部文件。
- [润色 Skill](skills/humantalk/SKILL.md)描述适用场景、模型调用和原意核查修复流程。
- [发布配置](release_config.json)记录当前选定的 checkpoint 和验证状态。
- [本地 LoRA 权重](weights/README.md)说明已下载文件的用途与加载要求。
- [验证状态与已知限制](docs/validation_status.md)汇总安装程序检查、历史推理结果、保真问题及 1704 待测项目。原始日志和内部来源记录保留在本地，不随本次 GitHub 材料上传。
- [本次 Mac 安装测试](docs/mac_install_status.md)记录从 GitHub 完整 Skill 完成 1704 配置、框架注册与内存保护的实际结果，不把配置通过标为生成通过。

## 当前准备状态

1704 的 LoRA 已下载，基模、adapter 与配套文件的哈希记录见[验证清单](assets/model_manifest.json)。公开安装配置尚未填写 adapter 下载地址，默认远端安装仍会停止；已有本地文件时，Skill 通过 `--verify-local-model` 校验并自动生成本机配置。1616 保留为历史记录，不作为当前发布权重。[权重说明](weights/README.md) · [验证状态](docs/validation_status.md)

2026 年 12 月 5 日来源权限已开放，确认当前目标是第 4 轮的 1704，而非后来续训至第 6 轮的最终权重。训练划分为 6,801 / 926 / 929。1704 的三条短文已在服务器 CPU 上完成真实生成，认证与空闲退出通过，但 README 标题和列表格式被改动；完整长文保真度仍待评测。

旧版 `checkpoint-1616` 的测试保持为历史结果，其完整 README 曾存在限定和说明遗漏。不能将旧版结果或当前三条短文的机械检查当作 1704 的完整质量评测。

本机为 M3 Mac、16 GiB 内存。2026 年 12 月 4 日用上一版发布包完成 macOS 安装入口预览、隔离依赖安装、更新、两个框架的润色 Skill 注册及脚本转发检查。原精度 Gemma 12B 需要更多内存，当前目标版本的硬件要求待实测。

2026 年 12 月 5 日已从 GitHub 下载完整安装 Skill，在本机真实安装到 `~/.humantalk`，校验复用 1704 权重并自动生成配置，两个框架的 Skill 注册及空输入转发检查通过。MPS / float16 参数存储至少需 22.3 GiB，超过本机 16.0 GiB；内存预检正确阻止加载，没有进行本机生成。

Windows x64 的 CPU 依赖解析已通过，Windows 实机验证待完成。当前固定的 PyTorch 2.11.0 缺少 Intel Mac 和 Windows ARM 安装包，入口会提前说明限制。安装成功后还需具备足够的内存或显存，才能运行模型。

上一版 12B 模型的 16 位参数存储约 24 GB，实际运行还需 KV cache、计算缓冲区和框架内存。该数字是参数存储估算。

当前 CPU 路径使用 float32，12B 参数存储约 48 GB。CUDA 和 MPS 路径选择 16 位精度。面向低内存设备的量化版本待适配和验证。

## 本地预览检查

在本目录运行以下命令，检查安装计划和配置。

```bash
python3 install.py --dry-run
python3 runtime/humantalk_local.py doctor --config release_config.json
```

预览输出中的 `selected_checkpoint` 为 `1704`，`installation_blocker` 说明当前缺项。接入时把核实过的基模、adapter 或合并权重、模板和系统指令填写到 `model`，然后更新检查点状态。公开分发可使用 Hugging Face 仓库 ID 和固定 revision。

## 把 GitHub 链接交给智能体

1. 将仓库链接发给 Codex 或 Claude Code，不需要用户下载或转发任何 Markdown 文件。
2. 发送下面这句话，智能体找到[标准安装 Skill](skills/humantalk-install/SKILL.md)，按当前框架和设备自动执行安装。

   ```text
   请按照这个仓库的安装 Skill 为我安装 HumanTalk，完成后检查结果：
   https://github.com/zjunlp/HumanTalk
   ```

3. 智能体将读取 Skill 的版本固定到同一 GitHub 提交，自动下载对应平台脚本、安装 ZIP 和哈希清单。校验后准备 Python 和独立依赖环境，获取或复用权重，注册两个 Skill 并检查结果。
4. 安装检查通过后新开会话，要求使用 HumanTalk 润色中文草稿。润色 Skill 调用本地模型，随后逐段对照原稿，核查和修复遗漏或误改。

联网、执行程序或写入用户目录时仍遵循智能体的权限确认。自动安装不会绕过权限或消除模型的内存要求，也不会替换 Codex / Claude Code 本身的主模型。已有本地模型时可由 Skill 校验并完成配置；没有本地权重或公开 adapter 地址时仍会明确停止。

## 安装程序如何工作（开发说明）

安装 Skill 自动选择 Windows x64 的 `Install-Windows.cmd` / PowerShell 引导脚本或 Apple Silicon macOS 的 `Install-macOS.command`，这些是内部执行入口，不要求用户手动运行。两个平台的引导程序从官方 release 下载已固定 SHA-256 的 uv，再准备 Python 3.12 和独立推理环境。Windows 入口在当前 PowerShell 进程中使用执行策略参数，以执行随包分发的安装脚本。安装器根据设备选择 PyTorch 后端，保留虚拟环境解释器路径，并在更新失败时恢复上一版安装。

安装位置默认为 `~/.humantalk`。首次安装下载软件依赖和所选模型，安装程序在用户配置中生成本地服务认证 token。模型加载在首次润色请求时执行，空闲五分钟后服务退出。

模型接入后可指定同版本的本地路径。缺失本地目录或权重分片时，程序会在安装推理依赖前报错。更换模型来源会清除原来源的固定 revision，也可用 `--base-revision`、`--adapter-revision` 显式指定。使用合并模型时将 `adapter` 留空。

智能体通过 `--framework` 选择当前使用的框架，用户要求时可安装到两个框架。安装器保存本机程序来源路径，已注册的安装 Skill 可用于后续检查和更新。模型获取地址由 `release_config.json` 指定，1704 地址仍待接入。

更新运行代码、Skill 或模型配置后，重新生成内部安装 ZIP 和清单。`dist/humantalk-install.md` 保留兼容旧的单文件分发记录，不再作为面向用户的正常安装入口。

```bash
python3 tools/build_install_skill.py
```

## 权限开放后的测试顺序

1. 核实 1704 所属训练版本、实际权重格式、配套基模、分词器、系统指令、模板和许可。
2. 下载对应文件并核对哈希，填写发布配置，重新生成完整安装 Skill。公开分发还需可供用户访问的下载地址；实验室服务器路径不能作为普通用户的下载来源。
3. 在具备足够资源的测试环境，用 GitHub 链接和标准 Skill 验证程序下载、环境准备、权重获取、Skill 注册、重复安装和更新；真实 Windows / Mac 结果分别记录，不以服务器测试代替。
4. 验证模型加载、真实生成、服务认证及空闲退出，并在 Codex / Claude Code 中验证发现 Skill、实际调用和结果交接。
5. 用相同的完整学术译稿、README 和中文博客样本核查保真度，记录原始输出、遗漏及修复情况。安装成功、结构检查通过与语义质量通过分别报告。

1704 来源、下载和三条短文功能测试已完成，公开权重地址、完整长文评测和框架内完整生成流程仍待完成。本机 16 GiB Mac 只用于安装及配置验证，不强行加载原精度 12B；平台或资源条件不足的测试继续标为待测。

## 模型调用

安装完成后，使用安装环境中的 Python 调用本地脚本。macOS 示例为

```bash
~/.humantalk/venv/bin/python ~/.humantalk/runtime/humantalk_local.py polish --input draft.md --output polished.md
```

Windows 使用 `%USERPROFILE%\.humantalk\venv\Scripts\python.exe` 和对应的 runtime 路径。Skill 中的包装脚本读取安装程序记录的解释器和配置路径。

客户端通过具有本地认证的 `127.0.0.1` 接口调用模型。正文通过 UTF-8 文件输入输出，生成达到输出预算时返回明确错误，源草稿可继续用于重试。

Codex 可用 `$humantalk`，Claude Code 可用 `/humantalk` 显式调用。智能体拿到润色稿后会与原稿逐段核对和修复，再交付。框架自动发现和选择 Skill 的行为遵循其当前版本和用户设置。

## 后续发布字段

发布目标为 [GitHub](https://github.com/zjunlp/HumanTalk) 和 [Hugging Face](https://huggingface.co/WangHX2026/HumanTalk-preview)。GitHub 代码仓库采用 MIT；1704 的 LoRA 发布许可、远端权重上传及安装器下载入口仍待确认。

GitHub 材料包含运行代码、两个标准 Skill、自动下载脚本、内部安装 ZIP、提示词、配置、模型卡和测试代码。`provenance/` 的原始日志、内部来源记录与本地模型权重不上传；可公开阅读的验证摘要见 `docs/validation_status.md`。模型托管平台的权重发布需另行核实来源和许可。

## 官方接入文档

[Codex Skills](https://developers.openai.com/codex/skills) · [Claude Code Skills](https://code.claude.com/docs/en/skills) · [uv Releases](https://github.com/astral-sh/uv/releases)
