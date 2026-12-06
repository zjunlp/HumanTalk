# 训练

HumanTalk 在 `google/gemma-4-12B-it` 上做了两阶段 LoRA 微调：先监督微调（SFT），再做偏好优化（DPO + RPO）。两个阶段都只用文本、不开思考模式，系统提示词与推理时相同（见 `humantalk/prompt.py`）。训练数据见 [HumanTalk-data](https://huggingface.co/datasets/WangHX2026/HumanTalk-data) 和 [DATA.md](DATA.md)。

本仓库不包含训练代码，下面记录复现所需的全部设置。

## LoRA 配置

| 项目 | 取值 |
| --- | --- |
| 目标模块 | 语言模型各层的 `q_proj`、`k_proj`、`v_proj`、`o_proj`、`gate_proj`、`up_proj`、`down_proj`（不动视觉、音频模块） |
| r / alpha / dropout | 16 / 32 / 0.05 |
| 精度 | bf16，SDPA 注意力，梯度检查点 |
| 最大序列长度 | 12,288 token（超长样本报错，不截断；实际没有样本超长） |

## 第一阶段：SFT

数据为 `sft` 配置的 12,411 条“问题稿 → 终稿”样本。输入为系统提示词加问题稿，只在终稿 token 和结束符上计算损失。

| 项目 | 取值 |
| --- | --- |
| 学习率 | 1e-4，warmup 3%，weight decay 0.01 |
| batch | 每卡 1，梯度累积 5，3 张 A800，有效 batch 15 |
| 训练轮数 | 共 4 个 epoch；第二阶段使用第 1 个 epoch 结束时的权重（step 828） |
| 随机种子 | 42 |

**编辑加权损失。** 润色任务中，终稿的大部分 token 是照抄原文，真正需要学习的是改动的地方。我们对原文和终稿做字符级 diff，再映射到终稿的每个 token 上：

- `copy`：与原文相同的 token，权重 1；
- `edit`：落在插入或替换片段中的 token，权重 3（纯删除时标记删除位置之后的那个 token）；
- `div`：从照抄转入改动的第一个 token，即终稿开始偏离原文的位置，权重 5。

损失按权重总和归一化，所有权重为 1 时等价于普通的交叉熵。结束符权重为 1，提示部分权重为 0。

## 第二阶段：DPO + RPO

从第一阶段的 LoRA 继续训练，参考模型就是这份 SFT 模型。数据为 `dpo` 配置的 4,270 对偏好数据（2,135 条 prompt）。

| 项目 | 取值 |
| --- | --- |
| 损失 | sigmoid DPO（β = 0.1）+ RPO：在 chosen 上加 NLL 项，系数 0.5 |
| 学习率 | 5e-6，cosine，warmup 5%，weight decay 0 |
| batch | 每卡 1，梯度累积 10，3 张 A800，有效 batch 30 |
| 训练轮数 | 1 个 epoch，共 143 步；发布版为最后一步（`checkpoint-143`） |
| 其他 | 关闭 dropout |

偏好数据怎样构造（SFT 模型的输出、植入缺陷得到 rejected、每条 prompt 两对）见 [DATA.md 的“DPO 偏好数据”](DATA.md#dpo-偏好数据)。

**DPO 项的 token 加权。** chosen 与 rejected 大部分内容相同，差异集中在被植入缺陷的地方。我们把两者按 token 对齐：

- 两边相同的部分，权重 0.5；
- 不同的部分，权重 3；
- 每个差异片段的第一个 token（分岔点，两边最后一次拥有相同上下文的位置），权重 5；纯删除时标记该侧的下一个 token。

每条序列的权重归一化到平均值为 1，使 β 的含义不变；参考模型的 log 概率按同样的权重计算。RPO 的 NLL 项沿用第一阶段的编辑加权。

## 训练过程中的检查

- 第一阶段每 250 步在验证集上计算一次损失，按 epoch 保存权重。
- 第二阶段在 160 条预留 prompt 构成的监控集上计算偏好准确率与 margin（只计算指标，不参与训练）。结束时监控集上的偏好准确率为 0.99，reward margin 为 9.54。

评测方法与结果见 [评测说明](../eval/README.md)。
