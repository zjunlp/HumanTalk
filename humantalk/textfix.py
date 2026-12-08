"""Repair characters that look right but are not the characters they look like, as left by PDF extraction.

Many PDF generators embed Chinese fonts whose Unicode table maps a glyph to a radical code point instead of the
ordinary character: 文 comes out as ⽂ (U+2F42, KANGXI RADICAL SCRIPT), 长 as ⻓ (U+2ED3), 用 as ⽤. They print the
same but are different characters to the model, to search and to diff. This module maps them back, together with
CJK compatibility ideographs, Latin ligatures (ﬁ) and invisible characters (zero-width spaces, soft hyphens).

Full-width punctuation is deliberately left alone: plain NFKC would turn ，（）： into ASCII and damage Chinese text.
"""
import re
import unicodedata

# Radical-supplement characters (U+2E80–U+2EF3) that print as a whole, ordinary character. Unicode gives them no
# compatibility mapping, so they are listed by hand. Component-only forms (⺅ ⺡ ⺘ ⻌ …) never stand alone in running
# text and are left as they are.
_SUPPLEMENT = {
    "⺁": "厂", "⺇": "几", "⺊": "卜", "⺎": "兀", "⺐": "尢", "⺒": "巳", "⺓": "幺", "⺔": "彐", "⺛": "旡",
    "⺜": "日", "⺝": "月", "⺞": "歺", "⺟": "母", "⺠": "民", "⺩": "王", "⺪": "疋", "⺯": "糸", "⺼": "月",
    "⺽": "臼", "⻄": "西", "⻅": "见", "⻆": "角", "⻇": "角", "⻉": "贝", "⻋": "车", "⻑": "長", "⻓": "长",
    "⻔": "门", "⻘": "青", "⻙": "韦", "⻚": "页", "⻛": "风", "⻜": "飞", "⻝": "食", "⻡": "首", "⻢": "马",
    "⻣": "骨", "⻤": "鬼", "⻥": "鱼", "⻦": "鸟", "⻧": "卤", "⻨": "麦", "⻩": "黄", "⻪": "黾", "⻫": "斉",
    "⻬": "齐", "⻭": "歯", "⻮": "齿", "⻯": "竜", "⻰": "龙", "⻱": "龜", "⻲": "亀", "⻳": "龟",
}
# Kangxi radicals whose compatibility mapping gives a traditional form that simplified Chinese text does not use.
_KANGXI_SIMPLIFIED = {"⼾": "户", "⾔": "言", "⾨": "门", "⾧": "长", "⾺": "马", "⿂": "鱼", "⿃": "鸟", "⾙": "贝", "⾞": "车",
                      "⾴": "页", "⾵": "风", "⾶": "飞", "⿓": "龙", "⿒": "齿", "⿑": "齐", "⿔": "龟", "⿆": "麦", "⿈": "黄"}
_INVISIBLE = re.compile("[​-‍⁠﻿­]")  # zero-width characters, BOM, soft hyphen


def _fix_char(ch: str, simplified: bool) -> str:
    cp = ord(ch)
    if 0x2F00 <= cp <= 0x2FD5:  # Kangxi radicals: all have a compatibility mapping
        return (_KANGXI_SIMPLIFIED.get(ch) if simplified else None) or unicodedata.normalize("NFKC", ch)
    if 0x2E80 <= cp <= 0x2EF3:  # radical supplement
        return _SUPPLEMENT.get(ch, ch)
    if 0xF900 <= cp <= 0xFAFF or 0x2F800 <= cp <= 0x2FA1F or 0xFB00 <= cp <= 0xFB06:  # compatibility ideographs, ﬁ ﬂ
        return unicodedata.normalize("NFKC", ch)
    if ch == " ":  # no-break space
        return " "
    return ch


_SUSPECT = re.compile("[⺀-⻳⼀-⿕豈-﫿ﬀ-ﬆ \U0002f800-\U0002fa1f]")


def fix_lookalikes(text: str) -> tuple[str, int]:
    """Return (repaired text, number of characters changed). Chinese is assumed to be simplified unless the text
    contains more traditional-only than simplified-only characters."""
    text2 = _INVISIBLE.sub("", text)
    removed = len(text) - len(text2)
    if not _SUSPECT.search(text2):
        return text2, removed
    simplified = _looks_simplified(text2)
    out, changed = [], removed
    for ch in text2:
        new = _fix_char(ch, simplified) if _SUSPECT.match(ch) else ch
        changed += new != ch
        out.append(new)
    return "".join(out), changed


_SIMPLIFIED_ONLY = set("这们个说时来为会对发经过还动没现问应长门马风飞页见车贝鱼鸟龙齐齿户东")
_TRADITIONAL_ONLY = set("這們個說時來為會對發經過還動沒現問應長門馬風飛頁見車貝魚鳥龍齊齒戶東")


def _looks_simplified(text: str) -> bool:
    s = sum(ch in _SIMPLIFIED_ONLY for ch in text)
    t = sum(ch in _TRADITIONAL_ONLY for ch in text)
    return s >= t
