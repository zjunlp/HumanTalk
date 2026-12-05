# 展示材料维护

交互成品是 [`../huggingface/studio/index.html`](../huggingface/studio/index.html)，双击即可预览。它也是 Hugging Face 静态 Space 的入口，无框架、CDN、分析脚本、远端推理或用户稿件存储。GitHub 和模型卡只使用可移植图片、原生折叠和链接；不要直接嵌脚本、虚构线上地址或放入训练服务器连接信息。

`samples.json` 仅收录经筛选可展示的合成测试样本、编辑批注和 `release_v1` 的 A–E 聚合计数。原稿逐字匹配 `tests/fixtures/real_smoke_cases.json`。三份输出逐字匹配服务器第 4 轮 checkpoint-1704 测试结果，保留末尾换行，摘要写在每条记录中；不要用训练参考、1616 输出或人工修稿替代。原训练目录编号与当前工作树场景编号可能不同，图中场景名称以该训练快照为准。三个样本不是正式 benchmark。

在项目根目录重建并检查：

```bash
python3 release/tools/build_showcase.py
node release/tests/showcase_browser.cjs --capture
python3 -m unittest discover -s release/tests -p 'test_*.py'
```

浏览器验收需 Node.js、Playwright 和 Chromium；可用 `CHROMIUM_PATH` 指向已有 Chromium。`--capture` 从真实界面生成两张模型卡 PNG；不带参数仅测试，不更新截图。图片采用系统中文字体，重新截图前请确认有中文字体。源 HTML/CSS/JS 在本目录；不要直接修改生成的单文件。模型发布工具按允许清单复制两张 PNG 和单文件 HTML；展示源码、测试、服务器记录和权重不会进入独立 Space。

## 可选：真实在线生成

默认静态页完全不包含请求模型的脚本。需要上传草稿到推理服务时才构建[独立的 GPU Space](live/README.md)：`python3 release/tools/prepare_live_space.py --model-package <模型包> --output <新目录>`。构建会加入独立发送按钮、隐私说明和同源 API；不会启动实例或上传权重。原始草稿仅在明确提交后送给该 Space，普通双稿对照仍只在浏览器中进行。GPU 回包可直接带回校样台；后端故障时不展示假结果。当前托管 GPU 与新生成路径未做线上实测。
