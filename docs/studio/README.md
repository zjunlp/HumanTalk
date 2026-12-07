# HumanTalk 在线校样室

[打开在线工作台](https://huggingface.co/spaces/pigqq123/humantalk-studio)

本目录保存在线校样室的单文件版本 `index.html`。它可以直接下载后用浏览器打开，也作为 Hugging Face Static Space 的前端使用。

当前功能包括：

- 导入 UTF-8 Markdown 或纯文本，在浏览器中逐条检查措辞、采纳、撤销和手动定稿；
- 对照原稿与定稿，检查增删及指定数字；
- 回放三份 `checkpoint-1704` 完整测试输入与真实模型输出；
- 查看训练、验证和测试集的聚合规模。

当前版本是静态工作台：不上传用户草稿、不保存历史，也不调用云端模型。浏览器规则给出的是编辑建议，不冒充 HumanTalk 模型生成。后续 Hugging Face 推理 API 跑通后，再将实时润色接入同一工作台。

模型权重、训练数据和本地验证记录不在本目录中。
