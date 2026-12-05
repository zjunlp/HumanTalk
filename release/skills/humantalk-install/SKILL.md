---
name: humantalk-install
description: 收到 HumanTalk GitHub 链接和安装请求时，自动获取仓库安装程序、准备模型环境并注册中文润色 Skill。支持校验复用本地 checkpoint-1704 权重；远端模型下载需要已发布地址。
---

# 通过 GitHub 链接安装 HumanTalk

用户只需给出 `https://github.com/zjunlp/HumanTalk` 并要求安装。由智能体读取仓库 README，找到本安装 Skill 并执行下面的流程。不要让用户另外下载、转发 Markdown 文件、解压发布包或手动执行安装命令。

## 获取安装 Skill 和程序

1. 将用户链接中的分支或标签解析为本次安装的 **40 位提交 SHA**，再从该提交读取 `release/skills/humantalk-install/SKILL.md`。后续脚本、安装清单和 ZIP 都使用同一提交，避免安装中途混入另一版文件。
2. 根据平台自动获取本 Skill 的 [macOS 脚本](scripts/install-from-github.sh)或 [Windows 脚本](scripts/install-from-github.ps1)，保存到智能体的临时目录。可用已有 GitHub 文件工具或 `gh api`；公开仓库也可用 `raw.githubusercontent.com`。GitHub Contents API 返回的 `content` 必须按 Base64 解码为文件，Windows 不可把 ZIP 当文本写入。
3. 仓库私有时使用当前用户已有的 GitHub 读取权限。无法访问就说明需要读取授权并停止，不要求用户把 token 粘进聊天、脚本或配置；不索取实验室 SSH 凭证。
4. 按下节选择模型来源和参数，执行对应脚本。脚本自行下载同一提交的 `release/dist/humantalk-install.json` 和 `humantalk-install.zip`，核对 SHA-256，解压到用户目录，再运行平台安装器。这些是内部安装材料，不是用户需要另找的 Skill。

Apple Silicon macOS 的调用方式如下。路径和提交 SHA 由智能体填写，框架根据当前用户工具选择。

```bash
bash "<智能体保存的 install-from-github.sh 路径>" --ref "<40位提交SHA>" --framework codex
```

Windows x64 的调用方式如下。

```powershell
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<智能体保存的 install-from-github.ps1 路径>" -Ref "<40位提交SHA>" -Framework claude
```

用户要求两个框架时选 `both`。联网、执行程序及用户目录写入遵循当前智能体的权限确认。下载、认证或校验失败就停止并返回具体错误，不连续轮询或反复启动安装。

## 自动确定模型来源

当前选定版本为 **`gemma-4-12b_lora_sft_v001 / checkpoint-1704`**，不是 1616，也不是后来续训至第 6 轮的最终 adapter。

- **已有本地模型**：优先使用用户给出的目录，或读取已有 `~/.humantalk/config.json` 的模型路径，不打印认证 token。在 HumanTalk 项目中也可检查 `release/weights/gemma-4-12B-it` 与 `release/weights/gemma-4-12b_lora_sft_v001/checkpoint-1704`。macOS 调用追加 `--verify-local-model --base-model "<基模目录>" --adapter "<1704目录>"`；Windows 追加 `-BaseModel "<基模目录>" -Adapter "<1704目录>"`。安装器校验全部文件及训练提示词后自动生成配置，不重复下载或复制约 24 GB 基模。
- **没有本地模型**：使用安装包 `release_config.json` 中已发布的模型仓库和固定 revision，由安装器下载并缓存。LoRA 需要基模和 adapter；不要猜测模型仓库 ID，不能仅凭文件夹名认定权重正确。当前公开 adapter 地址仍未接入，这种情况下只能报告缺项，不能声称模型下载或安装完成。
- **更新已有安装**：仅在用户要求更新或同意替换时，macOS 追加 `--replace-skill`，Windows 追加 `-ReplaceSkill`。若用户只问是否已安装，检查现有配置，不重装。模型路径指向现有文件，移动或删除原权重目录后需重新配置。

默认安装位置为 `~/.humantalk`。安装器准备 Python、独立依赖环境和系统指令，注册 `humantalk-install` 与 `humantalk`，生成本地服务认证配置。用户不需要自己写配置。

## 检查并交接

确认安装退出码为 0，读取实际安装目录的 `config.json`，核对 `selected_checkpoint` 为 1704 和真实模型路径。用配置的 `runtime.python` 执行 `runtime/humantalk_local.py doctor --config <已安装配置路径>`，检查依赖和模型文件，勿打印 token。

区分程序下载、环境与配置、框架注册、模型生成四个结果。原精度 12B 的参数本身约需 24 GB（16 位），运行还需额外内存；16 GiB Mac 可以完成配置，但不能安全生成。容量不足时不加载整模型、不反复启动服务，明确报告生成未通过，量化版本仍待适配。

安装成功后，后续会话可使用 Codex 的 `$humantalk` 或 Claude Code 的 `/humantalk`。具备足够资源时再用完整中文草稿验证真实调用，并按使用 Skill 逐段核对原稿、修复信息遗漏和结构误改。配置成功不等于框架内生成或语义保真通过。
