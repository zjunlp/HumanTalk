---
title: HumanTalk 在线试写
emoji: 🖋️
colorFrom: indigo
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: 使用 HumanTalk checkpoint-1704 润色一段中文，再逐句核对原稿。
---

# 中文校样室 · 可选的真实推理版

与无 GPU 的静态回放版不同，本版只在用户点击「发送原稿并润色」后向此 Space 的同源服务提交草稿。服务按请求加载 Gemma 4 12B 和 checkpoint-1704 LoRA；返回真实输出后可送回校样台逐句比较，不用预录样本冒充生成。不记录请求正文，不写入稿件文件；托管平台的网络与日志政策另行适用。不要提交私人或保密内容。

**部署前提（此版本未上线、未做托管实机验证）：**先发布经过校验的 adapter；在目标 Hugging Face **Docker Space** 的 Variables 中设置 `HUMANTALK_ADAPTER_ID` 和真实的 40 位 `HUMANTALK_ADAPTER_REVISION`。基模为固定版本的 `google/gemma-4-12B-it`。只使用官方 Hub 下载，不连接训练服务器。需足够的磁盘、主机内存和 NVIDIA 显存（16 位参数本身约 24 GB，另需运行余量）；此 Docker 方案不是 ZeroGPU，不承诺免费或不计费。没有 GPU 预算时请选择静态 Space。

本目录由维护者在项目根使用 `python3 release/tools/prepare_live_space.py --model-package <已准备的模型包目录> --output <新的空目录>` 生成。生成后仅将输出目录作为 **独立 Space** 的根目录；不要把整个项目或模型权重作为 Docker 构建上下文。先私有测试权重校验、真实生成、截断和繁忙提示，确认配额、流量限制和费用后再决定是否对公众开放。若 GPU、权重或生成失败，页面保留原稿并报告错误。
