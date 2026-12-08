<p align="center"><img src="../assets/banner_en.png" alt="HumanTalk: turn AI-flavored Chinese into human-written Chinese. 12B, runs locally, open weights and data" width="100%"></p>

<p align="center">
  <a href="https://github.com/zjunlp/HumanTalk/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/zjunlp/HumanTalk?style=flat-square&logo=github&label=stars&color=FFD43B&labelColor=111110"></a>
  <a href="https://huggingface.co/zjunlp/HumanTalk"><img alt="Hugging Face model" src="https://img.shields.io/badge/model-zjunlp%2FHumanTalk-FFD43B?style=flat-square&labelColor=111110&logo=huggingface&logoColor=white"></a>
  <a href="https://huggingface.co/zjunlp/HumanTalk"><img alt="Hugging Face downloads" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fhuggingface.co%2Fapi%2Fmodels%2Fzjunlp%2FHumanTalk&query=%24.downloads&label=downloads&style=flat-square&logo=huggingface&logoColor=white&color=FFD43B&labelColor=111110"></a>
  <a href="https://huggingface.co/datasets/zjunlp/HumanTalk-data"><img alt="Hugging Face dataset" src="https://img.shields.io/badge/dataset-HumanTalk--data-FFD43B?style=flat-square&labelColor=111110&logo=huggingface&logoColor=white"></a>
  <a href="../LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache_2.0-EDEDE8?style=flat-square&labelColor=111110"></a>
  <img alt="Base model google/gemma-4-12B-it" src="https://img.shields.io/badge/base-gemma--4--12B--it-EDEDE8?style=flat-square&labelColor=111110">
</p>

<p align="center"><a href="https://huggingface.co/zjunlp/HumanTalk">Model</a> · <a href="https://huggingface.co/datasets/zjunlp/HumanTalk-data">Dataset</a> · <a href="USAGE.md">Usage</a> · <a href="../eval/README.md">Evaluation</a> · <a href="../AGENTS.md">AGENTS.md</a> · <a href="../README.md">中文</a></p>

> The linked documentation (usage guide, evaluation details, data and training notes, AGENTS.md) is written in Chinese.

**HumanTalk is a 12B Chinese polishing model that runs on your own computer and fixes the "doesn't sound human" problem of AI-generated Chinese.** Stiff literal translation, run-on sentences, over-compressed technical prose, missing connectives: HumanTalk turns them into natural, clear, easy-to-read Chinese. It is trained to keep the meaning, numbers, terminology, code blocks and Markdown structure intact. Everything runs locally; your drafts are never uploaded to an online service.

**Light to deploy: a MacBook with 16 GB of memory is enough.** The model comes in four GGUF quantizations (Q4_K_M, Q6_K, Q8_0 and bf16); the smallest is only 7.4 GB. It runs on transformers, vLLM, llama.cpp and Ollama, can be served through an OpenAI-compatible API, and plugs into Claude Code and Codex as a Skill. Installation is a single `pip install`, and the model downloads automatically on first run. **[→ Quick start](#quick-start)**

<img src="../assets/overview_en.png" alt="Why HumanTalk: five writing scenarios; more readable than closed models; faithful first, then readable; only edits what needs editing. Who it's for: researchers and students, engineers and tech writers, translators and localizers, product and content teams" width="100%">

## Before and after

The five excerpts below come from the test set, one per scenario. They were shortlisted by HumanTalk's readability lead over Claude Opus 5.5 and then picked by hand. <b>Highlighter</b> marks text HumanTalk wrote; <b>red strikethrough</b> marks text it removed from the draft. The examples are Chinese, as is the model's task; HumanTalk's output is shown unedited. All 100 outputs are in [eval/outputs.jsonl](../eval/outputs.jsonl).

<img src="../assets/cases/01_academic_paper_en.png" alt="Academic paper: draft vs. HumanTalk rewrite" width="100%">

<img src="../assets/cases/02_technical_doc_en.png" alt="Technical docs: draft vs. HumanTalk rewrite" width="100%">

<img src="../assets/cases/03_textbook_en.png" alt="Textbook translation: draft vs. HumanTalk rewrite" width="100%">

<img src="../assets/cases/04_product_copy_en.png" alt="Product copy: draft vs. HumanTalk rewrite" width="100%">

<img src="../assets/cases/05_research_blog_en.png" alt="Academic blog: draft vs. HumanTalk rewrite" width="100%">

## Evaluation

<img src="../assets/eval_en.png" alt="Readability evaluation: HumanTalk's lead over each model on reading load, organization and coherence, and in total" width="100%">

On 100 test drafts unseen in training, Claude Sonnet 5.5 judged pairs of rewrites blind. Using only a short prompt, HumanTalk is more readable than Claude Opus 5.5, GPT-6.1 Sol and DeepSeek Flash given the same prompt. When the opponents instead use the nature-polishing prompt from [Yuan1z0825/nature-skills](https://github.com/Yuan1z0825/nature-skills), HumanTalk still leads Claude Opus 5.5 and DeepSeek Flash, and is slightly ahead of GPT-6.1 Sol.

<img src="../assets/dimensions_en.png" alt="Evaluation rubric: reading load, organization and coherence, and the issues each one checks" width="100%">

The test drafts cover five scenarios (academic papers 25, technical docs 25, textbooks 15, product copy 15, academic blogs 20). The judge reads both rewrites side by side, without the source and without knowing which model wrote which, checks for the issues above, and scores reading load, organization and coherence from −2 to +2 each; the total is their sum. Opponent settings, confidence intervals and win/tie/loss counts, per-scenario results, HumanTalk's meaning-fidelity review, and every system's outputs with per-item judgments are in [eval/](../eval/README.md).

## Quick start

### Install

```bash
git clone https://github.com/zjunlp/HumanTalk.git && cd HumanTalk
pip install -e .
humantalk install                          # start the setup wizard
```

`humantalk install` scans your memory and GPUs, recommends a way to run the model and a model file, installs what is needed, and asks whether to install HumanTalk as a Claude Code / Codex Skill. `humantalk doctor` shows your environment and saved settings at any time.

> [!TIP]
> **Want an AI agent to install it for you?** Paste this into Claude Code, Codex or another agent:
>
> ```text
> Please install the github.com/zjunlp/HumanTalk project locally. Its root directory has an AGENTS.md file for reference.
> ```
>
> **Prefer to install manually?** See [manual installation](USAGE.md#安装) (in Chinese).

### Use

```bash
humantalk polish draft.md -o polished.md   # polish draft.md and write the result to polished.md
cat draft.md | humantalk polish            # or read from standard input and print to the terminal
humantalk polish                           # alone: open a polishing page in the browser, served from this computer
humantalk serve                            # local service console: keep the model loaded; status, start, stop
```

`humantalk polish` typed alone in a terminal first loads the model on this computer (starting the local service if your settings use one), then opens the browser: paste or import a draft (.docx / PDF / .txt / .md), watch the result stream in with deletions struck through in the draft and new wording highlighted in the result, and find past runs in the history below. Splitting long documents is a switch, and the length limits match the command line; see [browser UI](USAGE.md#浏览器界面) (in Chinese).

The setup wizard downloads the model: from Hugging Face, from the HF Mirror (faster from mainland China; the wizard tests both and recommends one), or you point it at files you already have. You can choose the download directory too. The location is saved in the settings, and every run loads the model from there.

For long-document splitting, bad-chunk retries, JSON statistics and other options, as well as the Python API, serving (vLLM, llama.cpp, Ollama) and speed measurements, see the [usage guide](USAGE.md) (in Chinese).

> [!TIP]
> **Want to use it from an AI agent?** Run the command below to install HumanTalk as a Claude Code / Codex Skill (skip it if the setup wizard already did). After a restart, ask the agent to polish your Chinese text; it calls HumanTalk and checks the result against the original before handing it over.
>
> ```bash
> humantalk install --skill
> ```

## Files

The model is published on [Hugging Face](https://huggingface.co/zjunlp/HumanTalk); the installer picks a file for your device:

| File | Size | Measured peak memory ¹ | Recommended memory | Best for |
| --- | ---: | ---: | ---: | --- |
| `model-0000*-of-00007.safetensors` etc. | 23.4 GB | — | ≥ 28 GB free GPU memory | bf16 merged weights: transformers, vLLM |
| `humantalk-12b-Q8_0.gguf` | 12.7 GB | 14.3 GB | ≥ 24 GB | llama.cpp / Ollama; **recommended if memory allows**, nearly identical to bf16 |
| `humantalk-12b-Q6_K.gguf` | 9.8 GB | 11.4 GB | ≥ 16 GB | Close to Q8_0 in quality |
| `humantalk-12b-Q4_K_M.gguf` | 7.4 GB | 14.2 GB ² | ≥ 16 GB | Smallest (the `humantalk` default); occasionally less accurate than Q8_0 |
| `humantalk-12b-bf16.gguf` | 23.8 GB | 25.2 GB | ≥ 32 GB | Lossless GGUF |
| `lora/` | 262 MB | | | LoRA only, for use with `google/gemma-4-12B-it` |

¹ Maximum resident memory of `llama-server` on a Linux server (CPU only, 16k context); not yet measured on Apple Silicon.
² On x86 CPUs llama.cpp repacks Q4_K weights into a faster layout, which effectively keeps a second copy; without repacking (Mac, GPU) it is about the file size plus 1.5 GB.

This repository:

```text
HumanTalk/
├── humantalk/                 Python package: CLI, inference backends, long-document splitting
│   ├── web/                   browser UI (humantalk polish with no arguments)
│   └── skill/SKILL.md         Claude Code / Codex Skill (installed by humantalk install --skill)
├── integrations/
│   └── ollama/Modelfile       Ollama configuration
├── docs/                      Usage guide (install, CLI, serving, troubleshooting), training, data
├── eval/                      Judge prompts, every system's outputs, per-item judgments and statistics
├── assets/                    Images used by the README
└── AGENTS.md                  Installation procedure for agents
```

## Dataset

<img src="../assets/data_en.png" alt="Data pipeline: problem drafts, rounds of polishing, alignment and checks; construction of DPO preference data" width="100%">

**Five common Chinese writing scenarios.** Academic writing (papers and academic blogs), technical docs and READMEs, textbook translations and product marketing copy: the places where Chinese most often "reads awkwardly".

**Problem drafts come from real AI output.** LLM translations of 264 papers, 350 technical documents and passages from 5 textbooks, plus product copy and academic blogs written directly by LLMs. Literal translation, run-on sentences, noun pile-ups, over-compression and missing connectives are exactly the most common faults of AI-written Chinese.

**Finals are faithful first, then readable.** After several rounds of polishing, every final is aligned back to the problem draft paragraph by paragraph to restore anything dropped or changed. Product copy treats the draft as the only source of facts: prices, specifications and scope must match exactly, so it gets minimal patches only and an independent model review. Code blocks, headings, paragraphs and links are checked mechanically at every step.

All training and test data are public at [HumanTalk-data](https://huggingface.co/datasets/zjunlp/HumanTalk-data): 12,411 SFT samples, 4,270 DPO pairs and 1,048 test samples. Construction details are in [DATA.md](DATA.md) (in Chinese).

## Training

<img src="../assets/training_en.png" alt="Training: gemma-4-12B-it goes through edit-weighted SFT and weighted DPO + RPO to become HumanTalk" width="100%">

**Edits like an editor: only what needs editing.** A good editor does not rewrite a whole piece; they fix the few awkward spots. In a polished draft most of the text should stay as it is, and what is worth learning is the small set of changes. HumanTalk's training focuses on those changes: copied text has weight 1, edited text weight 3, and the token where the output first departs from the original weight 5. The model learns to judge where to edit and how, rather than rewriting whole paragraphs on instinct.

**Trained specifically not to break things.** Learning the right answer is not enough; the model also has to know what is wrong. In preference training, we take the model's own polished output and deliberately plant 2 to 15 defects, so it repeatedly compares the good and broken versions and learns to avoid the latter. About 40% are the subtlest and most dangerous kind, changes of meaning: reversed conditions and causes, A's action attributed to B, "may" turned into "will", technical terms swapped for look-alikes, premises and qualifiers silently dropped. The training signal is concentrated where the two versions fork, so the model remembers that one wrong step here changes the meaning.

Full hyperparameters are in [TRAINING.md](TRAINING.md) (in Chinese).

## Limitations

- Trained only for polishing Chinese; not suited to translation, summarization, expansion or polishing English.
- The output may still drop qualifiers, change heading wording or formatting, or alter the meaning. Before formal use, check facts, numbers, negations, conditions and technical literals against the original.
- Training samples are at most about 6,000 characters long; longer documents are split and polished piece by piece.

## License

Code, model and dataset are released under the [Apache License 2.0](../LICENSE). The base model `google/gemma-4-12B-it` is also Apache 2.0.
