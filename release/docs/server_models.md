# 服务器模型与训练时间

2026 年 12 月 3 日 14:19 的只读检查确认，HumanTalk 模型目录中有 10 个已训练版本，均有实际 LoRA adapter 和 trainer state。以下时间统一为北京时间，耗时由记录的开始与结束时间相减，四舍五入到秒。原始检查记录保留在本地；本页不公开服务器连接信息或内部路径。

## 训练时间

| 模型版本 | 开始时间（北京） | 完成时间（北京） | 起止耗时 |
| --- | --- | --- | --- |
| `qwen3.5-9b_lora_sft_v001` | 11-16 00:11:21 | 11-16 05:24:30 | 5小时13分09秒 |
| `qwen3.5-4b_lora_sft_v001` | 11-16 12:58:06 | 11-16 18:23:06 | 5小时25分00秒 |
| `qwen3.5-9b_lora_sft_v002` | 11-20 15:03:57 | 11-20 20:19:46 | 5小时15分49秒 |
| `qwen3.5-9b-base_lora_sft_v002` | 11-20 15:08:53 | 11-20 20:28:17 | 5小时19分24秒 |
| `gemma-4-12b_lora_sft_v002` | 11-20 22:48:37 | 11-21 02:23:31 | 3小时34分54秒 |
| `gemma-4-12b-base_lora_sft_v002` | 11-20 22:48:44 | 11-21 01:56:16 | 3小时07分32秒 |
| `gemma-4-12b_lora_sft_v003_ABG_L` | 11-28 22:31:13 | 11-29 05:15:24 | 6小时44分11秒 |
| `gemma-4-12b_lora_sft_v003_AB_L` | 11-29 00:32:43 | 11-29 06:08:00 | 5小时35分18秒 |
| `gemma-4-12b_lora_sft_v003_AB` | 11-29 00:43:56 | 11-29 05:14:07 | 4小时30分11秒 |
| `gemma-4-12b_lora_sft_v003_ABG` | 11-29 05:24:38 | 11-29 09:35:26 | 4小时10分49秒 |

年份均为 2026。原始 JSON 保留微秒精度时间和 Trainer 的 `train_runtime_seconds`，便于分别核对起止间隔及训练器计时。

## 基模、数据与 checkpoint

| 模型版本 | 实际基模 | 数据快照 | Epoch | 保存的 checkpoint 步数 |
| --- | --- | --- | --- | --- |
| `qwen3.5-9b_lora_sft_v001` | Qwen3.5-9B | abg_v001 | 3 | 1100、1110 |
| `qwen3.5-4b_lora_sft_v001` | Qwen3.5-4B | abg_v001 | 3 | 370、740、1110 |
| `qwen3.5-9b_lora_sft_v002` | Qwen3.5-9B | abg_v002 | 2 | 502、1004 |
| `qwen3.5-9b-base_lora_sft_v002` | Qwen3.5-9B-Base | abg_v002 | 2 | 502、1004 |
| `gemma-4-12b_lora_sft_v002` | gemma-4-12B-it | abg_v002 | 2 | 502、1004 |
| `gemma-4-12b-base_lora_sft_v002` | gemma-4-12B | abg_v002 | 2 | 500、502、1004 |
| `gemma-4-12b_lora_sft_v003_ABG_L` | gemma-4-12B-it | abg08_ABG_L | 4 | 494、988、1482、1976 |
| `gemma-4-12b_lora_sft_v003_AB_L` | gemma-4-12B-it | abg08_AB_L | 4 | 472、944、1416、1888 |
| `gemma-4-12b_lora_sft_v003_AB` | gemma-4-12B-it | abg08_AB | 4 | 382、764、1146、1528 |
| `gemma-4-12b_lora_sft_v003_ABG` | gemma-4-12B-it | abg08_ABG | 4 | 404、808、1212、1616 |

最新四组为对齐后 A/B/G 数据的消融实验。AB 为 A/B 短片段，L 为 A/B 合并长窗口，G 为完整文案。训练条数分别为 AB 6,112、ABG 6,453、AB_L 7,551、ABG_L 7,892，四组共用 79 条验证样本。

## 发布版本与历史记录

2026 年 12 月 4 日用户选定 Gemma `checkpoint-1704`。12 月 5 日权限开放后已核实它属于 `gemma-4-12b_lora_sft_v001`，匹配 `google/gemma-4-12B-it`，使用 `release_v1` 数据快照，train 6,801 / validation 926 / test 929。1704 是第 4 轮结束的权重，随后训练到第 6 轮的最终 adapter 没有被选用。权重已下载并校验，安装 Skill 支持本地校验配置；公开 adapter 下载地址待接入。

历史试用使用 `gemma-4-12b_lora_sft_v003_ABG / checkpoint-1616`。训练集为 A 3,542 + B 2,570 + G 341，共 6,453 条。该版本的 LoRA 和匹配基模已下载并完成哈希核对，来源记录保留在本地。GitHub README 中的 `A150_s0394_02_03` 逐字取自该模型归档的 `abg08_ABG/train.jsonl`，展示项目训练样本。

历史版本的 Linux CPU 真实生成和独立生命周期探针已完成，摘要见[验证状态](validation_status.md)。模型输出存在正文限定和说明遗漏，当前不标记保真通过；Windows/macOS 的实际运行和量化适配待验证。

发布评估仍需结合固定数据上的生成质量、事实保真和全文完整性结果。源记录中的最终验证损失可辅助理解训练过程，具体比较需使用相同数据与模型配置。

## 准备资料与验证状态

- [GitHub README 草稿](github_readme.md)面向本地安装和智能体使用。
- [Hugging Face 模型卡草稿](../huggingface/README.md)记录 1704 的发布准备状态。
- [标准安装 Skill](../skills/humantalk-install/SKILL.md)由智能体根据 GitHub 仓库链接自行获取，下载程序并安装，不要求用户先准备文件或发布包。
- [润色 Skill](../skills/humantalk/SKILL.md)提供完整草稿调用及结果复核流程。
- [发布配置](../release_config.json)记录模型选择、下载地址、许可和平台验证状态。
- [验证状态与已知限制](validation_status.md)区分历史实测与 1704 待测结果。

实际 Gemma 软件环境为 PyTorch 2.11.0、Transformers 5.23.0、PEFT 0.21.3、Accelerate 1.15.0、Safetensors 0.8.0。2026 年 12 月 4 日已完成 Apple Silicon Mac 隔离安装与更新验证，Windows x64 的 CPU 依赖解析通过，两平台的真实模型运行及量化加载待验证。Intel Mac 和 Windows ARM 缺少当前 PyTorch 版本的安装包。

GitHub 代码和 Skill 采用仓库的 MIT 许可；官方 Gemma 基模使用 Apache 2.0。发布 adapter 的许可需由模型所有者另行确认。[Gemma 4 许可页面](https://ai.google.dev/gemma/docs/gemma_4_license)
