---
title: HumanTalk 校样室
emoji: 🖋️
colorFrom: indigo
colorTo: yellow
sdk: static
app_file: index.html
pinned: false
short_description: 对照 checkpoint-1704 的真实改写，在浏览器里核查自己的两版中文稿。
---

# HumanTalk 校样室

**本地立即体验：**下载本目录的 `index.html`，用浏览器打开即可。GitHub 和模型仓库的文件查看器可能只显示代码；在文件页选择下载原文件，再用浏览器打开。无需安装依赖、模型或启动服务器。

1. 在「交互校样台」切换学术、README 和 Skill，开关修订痕迹；字面量标签只检查出现与否，不代表语义通过。
2. 选「对照自己的两稿」，粘贴原稿和已有改稿来比较。若只有原稿，可以复制请求，交给已配置本地 HumanTalk 的 Agent。页面本身不会替你生成改稿。
3. 在「训练数据手记」切换训练、验证和测试集。图表是 `release_v1` 的样本数，不是质量分数。

**数据边界：**仅包含三组完整合成短稿及 checkpoint-1704 在 Linux CPU 上的未修补输出、A–E 的聚合计数。无权重、用户稿件日志或遥测。自己的两稿只在本页内存中处理；点击复制才会写入剪贴板。页面刷新后不保留输入。

若需要「粘贴一份原稿 → 生成全新改稿」，维护者可另行准备同一界面的 GPU 推理版。它是独立 Docker Space，不是本静态页面打开一个开关就能使用的功能。当前没有已发布的 Space 链接。

**待授权发布：**本目录是独立的 Hugging Face **Static Space** 根目录；只需此 `README.md` 与 `index.html`，不需要 GPU、模型仓库访问令牌或常驻推理服务。此版没有创建线上 Space。得到发布授权后，将两文件放到目标 Space 的仓库根目录；确认匿名访问、交互正常，再将 GitHub README 和模型卡的本地演示入口换成真实 Space 链接。模型卡所在的模型仓库与 Space 是两个独立仓库。
