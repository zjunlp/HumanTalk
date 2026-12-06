"""Split long Markdown into chunks the model handles well, and put the results back together.

Training samples go up to about 6,000 characters (whole articles for some scenes). Documents
within that length are polished in one piece: splitting them makes the model see an incomplete
article, and it then tends to add headings. Longer documents are polished chunk by chunk.
Chunks break only at blank lines, never inside a fenced code block, and prefer to start at a heading. Everything between chunks (blank lines, leading
and trailing whitespace) is copied from the original unchanged.
"""
import re
from dataclasses import dataclass

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_CJK = re.compile("[\u4e00-\u9fff]")  # CJK unified ideographs


@dataclass
class Chunk:
    text: str
    separator: str  # text that followed this chunk in the original (blank lines, or trailing whitespace)
    prefix: str = ""  # text before the first chunk (leading blank lines)

    @property
    def needs_polish(self) -> bool:
        """Chunks without any Chinese (pure code, number tables, English) are passed through."""
        return bool(_CJK.search(self.text))


def _blocks(lines: list[str]) -> list[tuple[str, str]]:
    """Split lines into (block, following separator) at blank lines outside fenced code blocks."""
    blocks: list[tuple[str, str]] = []
    current: list[str] = []
    in_fence = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):
            in_fence = not in_fence
        if not in_fence and line.strip() == "" and current:
            j = i
            while j < len(lines) and lines[j].strip() == "":
                j += 1
            if j == len(lines):  # trailing blank lines
                blocks.append(("\n".join(current), "\n" + "\n".join(lines[i:j])))
                return blocks
            blocks.append(("\n".join(current), "\n" + "".join(l + "\n" for l in lines[i:j])))
            current, i = [], j
            continue
        current.append(line)
        i += 1
    if current:
        blocks.append(("\n".join(current), ""))
    return blocks


def split(text: str, max_chars: int = 6000) -> list[Chunk]:
    """Greedily pack blocks into chunks of at most ``max_chars`` characters.

    A single block longer than ``max_chars`` (for example one very long paragraph) becomes its own chunk.
    """
    lines = text.split("\n")
    k = 0
    while k < len(lines) - 1 and lines[k].strip() == "":
        k += 1
    prefix = "".join(l + "\n" for l in lines[:k])
    blocks = _blocks(lines[k:])

    chunks: list[Chunk] = []
    group: list[tuple[str, str]] = []
    size = 0

    def flush():
        body = "".join(b + s for b, s in group[:-1]) + group[-1][0]
        chunks.append(Chunk(body, group[-1][1]))

    # A document within the limit is never split; only longer ones prefer to break at headings.
    must_split = len(text) > max_chars
    for block, sep in blocks:
        heading_break = must_split and bool(_HEADING.match(block)) and size >= max_chars // 2
        if group and (size + len(block) > max_chars or heading_break):
            flush()
            group, size = [], 0
        group.append((block, sep))
        size += len(block) + len(sep)
    if group:
        flush()
    if chunks:
        chunks[0].prefix = prefix
    elif prefix:
        chunks.append(Chunk("", "", prefix))
    return chunks


def join(chunks: list[Chunk], outputs: list[str]) -> str:
    return "".join(c.prefix + out + c.separator for c, out in zip(chunks, outputs))
