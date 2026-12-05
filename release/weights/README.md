# 本地权重与历史记录

当前发布目标为 `gemma-4-12b_lora_sft_v001 / checkpoint-1704`。2026 年 12 月 5 日已从指定服务器目录下载，权重与 PEFT 配置的 SHA-256 均与服务器一致。

## 当前 1704 文件

- `gemma-4-12b_lora_sft_v001/checkpoint-1704/adapter_model.safetensors`：LoRA 权重，262,373,216 字节，SHA-256 为 `7c3d1fcc0a290d80de294388590dfd07aa233f178a629ee3b62d97b5511b59e8`。
- `gemma-4-12b_lora_sft_v001/checkpoint-1704/adapter_config.json`：PEFT 配置，LoRA `r=16`、`alpha=32`、`dropout=0.05`。
- `gemma-4-12b_lora_sft_v001/checkpoint-1704/README.md`：随该 checkpoint 保存的原始说明，不是项目的发布 README。

对应基模为 `google/gemma-4-12B-it`，可复用本地 `gemma-4-12B-it/`。其八个文件已重新计算哈希并通过核对。LoRA 本身不是完整模型，不能单独运行。

1704 是第 4 个 epoch 结束的检查点。源模型后来续训到第 6 个 epoch，本次没有改用续训后的最终 adapter。训练集为 A–E 的短文与长文组合，划分为 train 6,801 / validation 926 / test 929；不能套用历史 ABG 的 6,453 条统计。

下载记录和原始训练元数据保留在本地 `release/provenance/`，不上传到普通 Git。没有下载 optimizer、scheduler、随机数状态、训练参数二进制或训练数据正文。训练提示词和模板已另行保存；导出分词器与基模词表相同，但配置有差异，测试需明确所用配置。

权重当前仅下载到本地，尚未提供供普通用户下载的模型托管地址。已经上传到 GitHub 的单文件安装准备稿仍缺这一分发地址；本地下载成功不等于外部用户自动安装已经跑通。

## 历史 1616 文件

以下文件属于历史试用的 `gemma-4-12b_lora_sft_v003_ABG / checkpoint-1616`。

## 文件用途

- `gemma-4-12b_lora_sft_v003_ABG/checkpoint-1616/adapter_model.safetensors` 为第 4 轮结束时保存的 LoRA 权重。
- `gemma-4-12b_lora_sft_v003_ABG/checkpoint-1616/adapter_config.json` 为对应 PEFT 配置。

这两份文件保持服务器原始内容，仅存于本地。历史版本的匹配基模已下载到 `gemma-4-12B-it/`，包含权重、分词器、配置和聊天模板，八个文件的 SHA-256 均与训练服务器一致。来源与哈希记录保留在本地，摘要见[验证状态](../docs/validation_status.md)。LoRA 需要与对应基模一起运行。

`optimizer.pt`、随机数状态、scheduler 和其他续训状态不属于本次推理权重包。分词器仍需来自匹配基模，`assets/` 中的系统指令和聊天模板来自历史试用，1704 配套文件待核实；当前配置没有启用这些历史文件。

GitHub 上传不包含历史 adapter 配置、基模文件或任何二进制权重。本次下载也没有触发新的 GitHub 上传。权重目录通过 `.gitignore` 排除，避免误提交到普通 Git；正式上传模型托管平台时需单独选择这些文件并核实许可。
