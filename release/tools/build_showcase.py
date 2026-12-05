"""Build the self-contained static Space from reviewed, public-facing material."""
import hashlib
import json
from math import cos, exp, pi, sin
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def ink():
    strokes = []
    for strand in range(46):
        phase = strand / 45
        points = []
        for sample in range(241):
            position = sample / 240
            envelope = sin(pi * position) ** 0.7
            knot = exp(-((position - 0.34) / 0.24) ** 2)
            angle = position * 7.8 * pi + phase * 3.1
            horizontal = 6 + 488 * position + envelope * knot * (45 + 12 * phase) * cos(angle)
            vertical = (138 + (phase - 0.5) * (22 + 32 * envelope)
                        + envelope * (knot * (83 + 13 * phase) * sin(angle)
                                      + 32 * sin(2.6 * pi * position - 0.8 + phase)
                                      + knot * 18 * cos(angle * 2 + phase)))
            points.append(f"{horizontal:.1f},{vertical:.1f}")
        strokes.append('<path d="M' + ' '.join(points) + '"/>')
    return ''.join(strokes)


def build(live=False):
    folder = ROOT / "showcase"
    data = json.loads((folder / "samples.json").read_text(encoding="utf-8"))
    for example in data["examples"]:
        if hashlib.sha256(example["output"].encode()).hexdigest() != example["output_sha256"]:
            raise ValueError("模型输出与服务器摘要不一致：" + example["id"])
    replacements = {"@@CSS@@": (folder / "studio.css").read_text(encoding="utf-8"),
                    "@@JS@@": (folder / "studio.js").read_text(encoding="utf-8"), "@@INK@@": ink(),
                    "@@MODE@@": '<span><b>00</b> 在线推理请求</span>', "@@LIVE@@": "",
                    "@@DATA@@": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")}
    result = (folder / "template.html").read_text(encoding="utf-8")
    if live:
        result = result.replace("connect-src 'none'", "connect-src 'self'")
        replacements["@@MODE@@"] = '<a class="secondary" href="#live">输入原稿 · 在线试写 ↘</a>'
        replacements["@@LIVE@@"] = (folder / "live/form.html").read_text(encoding="utf-8")
        replacements["@@JS@@"] += "\n" + (folder / "live/live.js").read_text(encoding="utf-8")
    for marker, content in replacements.items():
        if result.count(marker) != 1:
            raise ValueError(marker)
        result = result.replace(marker, content)
    return result


if __name__ == "__main__":
    destination = ROOT / "huggingface/studio/index.html"
    destination.write_text(build(), encoding="utf-8")
    print(destination)
