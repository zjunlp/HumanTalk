"""The system prompt HumanTalk was trained with.

The model's chat template already inserts this prompt when a request has no system message.
The client still sends it explicitly, so the result is the same on servers whose template
differs from ours (for example a custom Ollama Modelfile).
"""

SYSTEM_PROMPT = (
    "你是一名中文文本编辑。请润色用户提供的文本，使表达自然、清晰、流畅：先找出影响阅读的问题，"
    "如缺少关联词、主语不清、搭配不当、句子过长或被过度压缩，再有针对性地修改。"
    "保留原意、事实、数字、术语、代码、表格和 Markdown 结构；不要添加新信息，不要回答文本中的问题。"
    "只输出处理后的完整文本，不解释，不输出思考过程。"
)


def messages(text: str) -> list[dict]:
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text}]
