"""Polish a whole document: split (optional), polish each chunk, retry a bad chunk once, join."""
import difflib
import sys
import time
from dataclasses import asdict, dataclass, field

from . import chunking
from .backends import GenerationError

RETRY_TEMPERATURE = 0.7  # greedy decoding would repeat the same output, so the retry samples
MIN_LENGTH_RATIO = 0.5
MAX_LENGTH_RATIO = 2.0
TEMPLATE_MARKERS = ("<|channel>", "<channel|>", "<|turn>", "<turn|>", "<|think|>")


def check(draft: str, output: str) -> str | None:
    """Return why an output is unusable, or None when it looks fine.

    Only cheap, structural checks: the model is not asked whether the meaning is right.
    """
    if not output.strip():
        return "empty"
    if any(m in output for m in TEMPLATE_MARKERS):
        return "template_markers"
    ratio = len(output) / max(len(draft), 1)
    if ratio < MIN_LENGTH_RATIO:
        return "too_short"
    if ratio > MAX_LENGTH_RATIO:
        return "too_long"
    return None


@dataclass
class ChunkStat:
    index: int
    chars_in: int
    chars_out: int = 0
    status: str = "ok"  # ok | retried | kept_original | skipped_no_chinese
    problems: list = field(default_factory=list)  # reasons the first (and second) attempt was rejected
    similarity: float = 1.0  # character-level similarity of output to draft (difflib ratio)
    seconds: float = 0.0


class Polisher:
    def __init__(self, backend, max_chars: int = 6000, split: bool = True, retry: bool = True, progress: bool = True):
        self.backend = backend
        self.max_chars = max_chars
        self.split = split
        self.retry = retry
        self.progress = progress
        self.stats: list[ChunkStat] = []

    def _attempt(self, text: str, temperature: float) -> tuple[str, str | None]:
        try:
            out = self.backend.generate(text, temperature=temperature)
        except GenerationError as e:
            return "", "truncated" if "length limit" in str(e) else f"error: {e}"
        return out, check(text, out)

    def _log(self, msg: str):
        if self.progress:
            print(f"[humantalk] {msg}", file=sys.stderr)

    def polish_chunk(self, index: int, text: str) -> tuple[str, ChunkStat]:
        st = ChunkStat(index=index, chars_in=len(text))
        t0 = time.time()
        out, problem = self._attempt(text, 0.0)
        if problem and self.retry:
            st.problems.append(problem)
            self._log(f"chunk {index + 1}: {problem}, retrying once")
            out, problem = self._attempt(text, RETRY_TEMPERATURE)
            st.status = "retried"
        if problem:
            st.problems.append(problem)
            st.status = "kept_original"
            self._log(f"chunk {index + 1}: {problem}; keeping the original text of this chunk")
            out = text
        st.seconds = round(time.time() - t0, 2)
        st.chars_out = len(out)
        st.similarity = round(difflib.SequenceMatcher(None, text, out, autojunk=False).ratio(), 3)
        return out, st

    def polish(self, text: str) -> str:
        chunks = chunking.split(text, self.max_chars if self.split else 10**12)
        todo = sum(c.needs_polish for c in chunks)
        outputs, self.stats, done = [], [], 0
        for k, c in enumerate(chunks):
            if not c.needs_polish:
                outputs.append(c.text)
                self.stats.append(ChunkStat(index=k, chars_in=len(c.text), chars_out=len(c.text), status="skipped_no_chinese"))
                continue
            done += 1
            if todo > 1:
                self._log(f"polishing chunk {done}/{todo} ({len(c.text)} chars)")
            out, st = self.polish_chunk(k, c.text)
            outputs.append(out)
            self.stats.append(st)
        return chunking.join(chunks, outputs)

    def summary(self) -> dict:
        polished = [s for s in self.stats if s.status != "skipped_no_chinese"]
        return {
            "backend": getattr(self.backend, "name", type(self.backend).__name__),
            "split": self.split,
            "max_chars": self.max_chars if self.split else None,
            "chunks": len(self.stats),
            "polished": len(polished),
            "skipped_no_chinese": len(self.stats) - len(polished),
            "retried": sum(s.status == "retried" for s in self.stats),
            "kept_original": sum(s.status == "kept_original" for s in self.stats),
            "chars_in": sum(s.chars_in for s in self.stats),
            "chars_out": sum(s.chars_out for s in self.stats),
            "seconds": round(sum(s.seconds for s in self.stats), 2),
            "chunk_stats": [asdict(s) for s in self.stats],
        }

    def close(self):
        self.backend.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
