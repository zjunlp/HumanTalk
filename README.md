<p align="center"><img src="assets/banner.png" alt="HumanTalk：把 AI 腔的中文，改成人写的中文。12B、本地运行、开源权重与数据" width="100%"></p>

<p align="center">
  <a href="https://github.com/zjunlp/HumanTalk/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/zjunlp/HumanTalk?style=flat-square&logo=github&label=stars&color=FFD43B&labelColor=111110"></a>
  <a href="https://huggingface.co/zjunlp/HumanTalk"><img alt="Hugging Face 模型" src="https://img.shields.io/badge/model-zjunlp%2FHumanTalk-FFD43B?style=flat-square&labelColor=111110&logo=huggingface&logoColor=white"></a>
  <a href="https://huggingface.co/zjunlp/HumanTalk"><img alt="Hugging Face 下载量" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fhuggingface.co%2Fapi%2Fmodels%2Fzjunlp%2FHumanTalk&query=%24.downloads&label=downloads&style=flat-square&logo=huggingface&logoColor=white&color=FFD43B&labelColor=111110"></a>
  <a href="https://huggingface.co/datasets/zjunlp/HumanTalk-data"><img alt="Hugging Face 数据集" src="https://img.shields.io/badge/dataset-HumanTalk--data-FFD43B?style=flat-square&labelColor=111110&logo=huggingface&logoColor=white"></a>
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache_2.0-EDEDE8?style=flat-square&labelColor=111110"></a>
  <img alt="基模 google/gemma-4-12B-it" src="https://img.shields.io/badge/base-gemma--4--12B--it-EDEDE8?style=flat-square&labelColor=111110">
</p>

<p align="center"><a href="https://huggingface.co/zjunlp/HumanTalk">模型</a> · <a href="https://huggingface.co/datasets/zjunlp/HumanTalk-data">数据集</a> · <a href="docs/USAGE.md">使用说明</a> · <a href="eval/README.md">评测</a> · <a href="AGENTS.md">AGENTS.md</a> · <a href="docs/README_en.md">English</a></p>

<p align="center"><i>A local 12B model that turns AI-flavored Chinese into natural, human-written Chinese, keeping meaning, numbers, terms, code and Markdown intact.</i></p>

**HumanTalk 是一个在你自己电脑上运行的 12B 中文润色模型，专治 AI 生成文本中常见的“不说人话”问题。** 无论是机器翻译的生硬直译、长句堆砌，还是技术文档中过度压缩、缺少关联词的表达，HumanTalk 都能将其转化为自然、清晰、易读的中文。该模型在训练时严格遵循保留原意、数字、专业术语、代码块和 Markdown 结构的原则。整个润色过程都在本地完成，无需将稿件上传到任何在线服务。

**部署要求低，16 GB 内存的 MacBook 即可运行。** 模型提供了 Q4_K_M、Q6_K、Q8_0 和 bf16 四种 GGUF 量化版本，最小版本只有 7.4 GB。它支持 transformers、vLLM、llama.cpp 和 Ollama 等主流推理框架，提供兼容 OpenAI 的 API 服务，也能作为 Skill 接入 Claude Code、Codex。安装只需执行一行 `pip install` 命令，首次运行会自动下载模型文件。 **[→ 快速开始](#快速开始)**

<img src="assets/overview.png" alt="为什么用 HumanTalk：五类写作场景；可读性超过闭源大模型；先保真，再求好读；只改该改的地方。适合谁：科研人员与研究生、工程师与技术写作者、译者与本地化团队、产品与内容运营" width="100%">

## 润色前后

以下五个片段取自测试集，每类场景一个，按 HumanTalk 相对 Claude Opus 5.5 的可读性领先分数筛选后人工挑选。<b>荧光笔</b>标出 HumanTalk 新写的文字，<b>红色删除线</b>标出原稿中被改掉的文字；HumanTalk 的输出未经任何修改，全部 100 条润色输出见 [eval/outputs.jsonl](eval/outputs.jsonl)。

<img src="assets/cases/01_academic_paper.png" alt="学术论文：原稿与 HumanTalk 改写对照" width="100%">

<img src="assets/cases/02_technical_doc.png" alt="技术文档：原稿与 HumanTalk 改写对照" width="100%">

<img src="assets/cases/03_textbook.png" alt="教材译文：原稿与 HumanTalk 改写对照" width="100%">

<img src="assets/cases/04_product_copy.png" alt="产品文案：原稿与 HumanTalk 改写对照" width="100%">

<img src="assets/cases/05_research_blog.png" alt="学术博客：原稿与 HumanTalk 改写对照" width="100%">

## 评测结果

<img src="assets/eval.png" alt="可读性评测：HumanTalk 相对各模型在阅读负担、信息组织、语法连贯三个维度上的优势与合计" width="100%">

在 100 条训练时没有见过的测试稿上，由 Claude Sonnet 5.5 对两份改写做盲评。HumanTalk 只用一句简短的提示词，可读性领先使用同一提示词的 Claude Opus 5.5、GPT-6.1 Sol 和 DeepSeek Flash；对手换成 [Yuan1z0825/nature-skills](https://github.com/Yuan1z0825/nature-skills) 中的 nature-polishing 提示词后，HumanTalk 仍领先 Claude Opus 5.5 和 DeepSeek Flash，并小幅领先 GPT-6.1 Sol。

<img src="assets/dimensions.png" alt="评测维度：阅读负担、信息组织、语法连贯，以及各自检查的问题" width="100%">

测试稿覆盖五类场景（学术论文 25、技术文档 25、教材 15、产品文案 15、学术博客 20）。裁判同时阅读两份改写，不看原文，也不知道它们来自哪个模型，逐项排查上图列出的问题，在阅读负担、信息组织、语法连贯三个维度上各给出 −2 到 +2 的相对分，合计为三者之和。对手配置、置信区间与胜负场次、分场景结果、HumanTalk 的含义可靠性评审，以及每个系统的全部输出和逐条评审记录，见 [eval/](eval/README.md)。

## 快速开始

### 安装

```bash
git clone https://github.com/zjunlp/HumanTalk.git && cd HumanTalk
pip install -e .
humantalk install                          # 启动安装向导
```

`humantalk install` 会扫描本机的内存和显卡，推荐运行方式和模型文件，替你安装所需依赖，并询问是否把 HumanTalk 安装为 Claude Code / Codex 的 Skill。`humantalk doctor` 可以随时查看本机的运行环境和已保存的设置。

> [!TIP]
> **想让 AI 智能体帮你装？** 直接把下面的文字复制到 Claude Code、Codex 等智能体的对话框：
>
> ```text
> 请帮我安装 github.com/zjunlp/HumanTalk 项目到本地，该项目根目录下有一个 AGENTS.md 文件供你参考。
> ```
>
> **想手动安装？** 见 [手动安装](docs/USAGE.md#安装)。

### 使用

```bash
humantalk polish draft.md -o polished.md   # 对 draft.md 进行润色，结果写入 polished.md
cat draft.md | humantalk polish            # 也可以从标准输入流读取，结果打印到终端
humantalk polish                           # 不带参数：在浏览器里打开润色界面（服务运行在本机）
humantalk serve                            # 本地服务控制台：让模型常驻后台，查看状态、启动或停止
```

在终端中不带参数运行 `humantalk polish`，会先在本机把模型加载好（设置里用本地服务时先启动服务），再打开浏览器：粘贴或导入（.docx / PDF / .txt / .md）原稿，边生成边显示，原稿标出删去的文字，结果标出新写的文字，下方保留润色记录。长文分片做成了开关，长度上限与命令行一致，见 [浏览器界面](docs/USAGE.md#浏览器界面)。

模型文件在安装向导里下载：可以选 Hugging Face 主站、HF Mirror 镜像（国内网络推荐，向导会测速并推荐），或者直接使用已经下载好的文件；下载目录也可以自己选。模型的位置会记进设置，之后推理直接从本地加载。

长文切分、坏块重写、JSON 统计等命令行参数，以及 Python 调用、部署成服务（vLLM、llama.cpp、Ollama）和速度实测，见 [使用说明](docs/USAGE.md)。

> [!TIP]
> **想直接接入 AI 智能体使用？** 运行下面的命令，把 HumanTalk 安装为 Claude Code / Codex 的 Skill（安装向导里已经装过的可以跳过）。重启后在对话里说“帮我润色这段”即可调用，智能体会在交付前对照原文核对事实。
>
> ```bash
> humantalk install --skill
> ```

## 文件

模型发布在 [Hugging Face](https://huggingface.co/zjunlp/HumanTalk)，安装程序按设备自动选择：

| 文件 | 大小 | 实测峰值内存 ¹ | 建议内存 | 适合 |
| --- | ---: | ---: | ---: | --- |
| `model-0000*-of-00007.safetensors` 等 | 23.4 GB | — | 空闲显存 ≥ 28 GB | bf16 合并权重：transformers、vLLM |
| `humantalk-12b-Q8_0.gguf` | 12.7 GB | 14.3 GB | ≥ 24 GB | llama.cpp / Ollama，**内存够时推荐**，与 bf16 输出几乎一致 |
| `humantalk-12b-Q6_K.gguf` | 9.8 GB | 11.4 GB | ≥ 16 GB | 质量接近 Q8_0 |
| `humantalk-12b-Q4_K_M.gguf` | 7.4 GB | 14.2 GB ² | ≥ 16 GB | 体积最小（`humantalk` 默认），偶尔不如 Q8_0 准确 |
| `humantalk-12b-bf16.gguf` | 23.8 GB | 25.2 GB | ≥ 32 GB | 无损 GGUF |
| `lora/` | 262 MB | | | 只含 LoRA，配合 `google/gemma-4-12B-it` 使用 |

¹ Linux 服务器上 `llama-server`（纯 CPU，16k 上下文）的最大常驻内存；Apple Silicon 尚未实测。
² x86 CPU 上 llama.cpp 会把 Q4_K 权重重排成更快的格式，相当于多占一份；不重排时（Mac、GPU）约为文件大小加 1.5 GB。

本仓库：

```text
HumanTalk/
├── humantalk/                 Python 包：命令行、推理后端、长文切分
│   ├── web/                   浏览器界面（不带参数的 humantalk polish）
│   └── skill/SKILL.md         Claude Code / Codex Skill（humantalk install --skill 安装）
├── integrations/
│   └── ollama/Modelfile       Ollama 配置
├── docs/                      使用说明（安装、命令行、部署、排错）、训练、数据
├── eval/                      评测提示词、各系统输出、逐条评审记录与统计
├── assets/                    README 用到的图片
└── AGENTS.md                  给智能体的安装流程
```

## 数据集构建

<img src="assets/data.png" alt="数据构建流程：问题稿、多轮润色、对齐与核对；DPO 偏好数据的构造" width="100%">

**覆盖五类常见中文写作场景。** 学术写作（学术论文、学术博客）、技术文档与 README、教材译文、产品宣传文案，都是中文写作中最常遇到“读着别扭”的地方。

**问题稿来自 AI 的真实产出。** 264 篇论文、350 篇技术文档和 5 本教材片段的大模型中文译稿，以及大模型直接写出的产品文案与学术博客。直译腔、长句堆叠、名词堆砌、过度压缩、关联词缺失，正是 AI 写中文时最常见的毛病。

**终稿先保真，再求好读。** 每份终稿经多轮润色后，还要逐段对齐回问题稿，补回润色中漏掉或改错的信息；产品文案以原稿为唯一事实基准，价格、参数、适用范围必须与原稿完全一致，只打最小补丁，并经过独立模型复审；每一步都机械核对代码块、标题、段落和链接。

全部训练与测试数据公开在 [HumanTalk-data](https://huggingface.co/datasets/zjunlp/HumanTalk-data)：SFT 12,411 条、DPO 4,270 对、测试 1,048 条。构造细节见 [docs/DATA.md](docs/DATA.md)。

## 训练流程

<img src="assets/training.png" alt="训练流程：gemma-4-12B-it 经编辑加权 SFT 与加权 DPO + RPO 得到 HumanTalk" width="100%">

**像编辑一样动刀，只改该改的地方。** 好的编辑不会把整篇稿子推倒重写，而是精准地改掉别扭的那几处。一篇润色稿里，大部分文字本就该原样保留，真正值得学的是少数改动。HumanTalk 在训练中把注意力放在这些改动上：照抄原文的部分权重为 1，改动处权重为 3，开始偏离原文的那个关键位置权重为 5。于是模型学会的是判断“哪里该改、怎么改”，而不是凭感觉整段重写。

**专门练过“不改错”。** 只学正确答案还不够，模型还得知道什么是错的。在偏好训练阶段，我们拿模型自己的润色结果，有意植入 2 到 15 处缺陷，让它在“好版本”和“坏版本”之间反复比较、学会避开。其中约 40% 是最隐蔽也最危险的改意错误：把条件和因果的关系弄反、把 A 做的事安到 B 头上、把“可能”改成“一定”、把专业术语换成看似相近的词、悄悄删掉前提和限定。训练信号集中在两个版本开始分岔的位置，让模型准确记住“在这里一步走错，意思就变了”。

完整超参数见 [docs/TRAINING.md](docs/TRAINING.md)。

## 局限

- 只针对中文润色训练，不适合翻译、摘要、扩写或英文润色。
- 模型输出仍可能遗漏限定条件、改动标题措辞或格式、改变原意。用于正式场合前，请对照原文核对事实、数字、否定、条件和技术字面量。
- 训练样本最长约 6,000 字，更长的文稿会被切分后逐段处理。

## 许可

代码、模型与数据集均以 [Apache License 2.0](LICENSE) 发布。基模 `google/gemma-4-12B-it` 同为 Apache 2.0。
