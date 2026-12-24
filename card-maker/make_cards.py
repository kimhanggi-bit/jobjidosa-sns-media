#!/usr/bin/env python3
"""제목과 본문으로 인스타그램 카드(1080x1350 PNG) 묶음을 만든다. 사용법은 README.md 참고."""
import argparse
import hashlib
import io
import json
import math
import re
import sys
import unicodedata
import urllib.request
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont, ImageOps

# 글꼴은 저장소에 넣지 않는다. 이유는 README 의 "글꼴" 참고.
FONT_URL = ("https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9"
            "/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf")
FONT_SHA256 = "194018e6b2b293a7964f037b25c0249ce1418bc9ab3c971060a03aa57861e252"
FONT_CACHE = Path.home() / ".cache" / "card-maker" / "NotoSansKR-wght.ttf"

# media/ 의 기존 카드에서 잰 값
W, H = 1080, 1350
NAVY, CREAM, ORANGE = "#102A43", "#FFFDF7", "#F2994A"
INK, GRAY, MARK, WHITE = "#1F2933", "#6B7280", "#FFF0C2", "#FFFFFF"
LEFT, RIGHT = 90, 990
TEXT_W = RIGHT - LEFT
BODY_BOTTOM = 1190  # 아래는 말풍선 자리
REGULAR, MEDIUM, BOLD = 400, 500, 700

DEFAULTS = {
    "thread": {"label": "JOB지도사 | 코치의 메모", "cta": "", "pill": "캡처보다 저장! 필요할 때 다시 보세요"},
    "blog": {"label": "JOB지도사 | 취업블로그", "cta": "블로그 전문 보기", "pill": ""},
}
HANDLE = "@jobjidosa"


class CardError(Exception):
    """카드를 온전하게 만들 수 없을 때. 잘린 카드를 내보내는 대신 멈춘다."""


# ---------- 글자 ----------

@lru_cache(maxsize=None)
def font_bytes():
    """처음 한 번 내려받아 저장소 밖에 두고, 정해 둔 파일이 맞는지 매번 확인한다."""
    if FONT_CACHE.exists():
        data = FONT_CACHE.read_bytes()
        if hashlib.sha256(data).hexdigest() == FONT_SHA256:
            return data
    try:
        with urllib.request.urlopen(FONT_URL, timeout=60) as r:
            data = r.read()
    except OSError as e:
        raise CardError(f"글꼴을 내려받지 못했습니다: {e}") from e
    if hashlib.sha256(data).hexdigest() != FONT_SHA256:
        raise CardError("내려받은 글꼴이 정해 둔 파일과 다릅니다.")
    FONT_CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FONT_CACHE.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(FONT_CACHE)
    return data


@lru_cache(maxsize=None)
def font(size, weight=REGULAR):
    f = ImageFont.truetype(io.BytesIO(font_bytes()), size)
    f.set_variation_by_axes([weight])
    return f


@lru_cache(maxsize=None)
def glyphs():
    with TTFont(io.BytesIO(font_bytes()), lazy=True) as f:
        return frozenset(f.getBestCmap())


REPLACE = {"\t": " ", "\u2011": "-", "\u2212": "-", "\u2027": "·", "\u30fb": "·", "\uff65": "·"}


def is_emoji(ch):
    return ord(ch) >= 0x1F000 or 0x2600 <= ord(ch) <= 0x27BF


def clean(text, warnings):
    """글꼴에 없는 글자를 처리한다. 빈칸류는 보통 빈칸으로, 이모지는 빼고, 나머지는 오류."""
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    out, dropped, missing = [], set(), set()
    for ch in text:
        ch = REPLACE.get(ch, ch)
        cat = unicodedata.category(ch)
        if ch == "\n":
            out.append(ch)
        elif cat == "Zs":
            out.append(" ")
        elif cat in ("Cc", "Cf", "Mn", "Me", "Zl", "Zp"):
            continue  # 폭 없는 문자, 이모지 꾸밈 문자
        elif ord(ch) in glyphs():
            out.append(ch)
        elif is_emoji(ch):
            dropped.add(ch)
        else:
            missing.add(ch)
    if missing:
        names = ", ".join(f"{c} (U+{ord(c):04X})" for c in sorted(missing))
        raise CardError(f"글꼴에 없는 글자가 있습니다: {names}. 다른 글자로 바꿔 주세요.")
    if dropped:
        warnings.append("글꼴에 없는 이모지를 뺐습니다: " + " ".join(sorted(dropped)))
    lines = [re.sub(r" {2,}", " ", ln).strip() for ln in "".join(out).split("\n")]
    return "\n".join(lines).strip()


def width(text, f):
    return f.getlength(text)


def wrap(text, f, max_w):
    """띄어쓰기에서 줄을 바꾸고, 한 단어가 한 줄보다 길 때만 글자 단위로 나눈다."""
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}" if cur else word
        if width(trial, f) <= max_w:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        while width(word, f) > max_w:
            n = 1
            while width(word[: n + 1], f) <= max_w:
                n += 1
            lines.append(word[:n])
            word = word[n:]
        cur = word
    return lines + [cur] if cur else lines


def wrap_even(text, f, max_w):
    """줄 수는 그대로 두고 줄 길이를 고르게 한다(제목용)."""
    best = wrap(text, f, max_w)
    lo, hi = max_w // 3, max_w
    while hi - lo > 8:
        mid = (lo + hi) // 2
        trial = wrap(text, f, mid)
        if len(trial) == len(best):
            best, hi = trial, mid
        else:
            lo = mid
    return best


def wrap_tidy(text, f, max_w):
    """마지막 줄에 한 단어만 남으면 줄 수를 늘리지 않는 범위에서 폭을 조금 줄인다."""
    best = wrap(text, f, max_w)
    for w in range(max_w, round(max_w * 0.8), -12):
        trial = wrap(text, f, w)
        if len(trial) != len(best):
            break
        if len(trial) == 1 or width(trial[-1], f) >= max_w * 0.28:
            return trial
    return best


# ---------- 입력 ----------

@dataclass
class Block:
    kind: str  # para, bullet, check, number
    text: str
    marker: str = ""
    strong: bool = False
    tight: bool = False  # 윗줄과 붙여 쓴 줄


@dataclass
class Section:
    heading: str
    tag: str
    blocks: list


LIST_PATTERNS = [
    ("check", re.compile(r"^[-*] \[[ xX]?\] ?(.+)$")),
    ("bullet", re.compile(r"^[-*·•] ?(?!\*)(.+)$")),
    ("number", re.compile(r"^(\d{1,2}[.)]) (.+)$")),
]


def parse_body(body):
    sections = [Section("", "", [])]
    after_blank = True
    for line in body.split("\n"):
        if not line:
            after_blank = True
            continue
        head = re.match(r"^#{2,4} (.+)$", line)
        if head:
            sections.append(Section(head[1], "", []))
            after_blank = True
            continue
        block = None
        for kind, pat in LIST_PATTERNS:
            m = pat.match(line)
            if m:
                block = Block(kind, m[m.lastindex], m[1] if kind == "number" else "")
                break
        if block is None:
            block = Block("para", line, tight=not after_blank)
        m = re.match(r"^\*\*(.+)\*\*$", block.text)
        if m:
            block.text, block.strong = m[1], True
        block.text = block.text.replace("**", "")
        sections[-1].blocks.append(block)
        after_blank = False
    return [s for s in sections if s.blocks or s.heading]


def load(path, args):
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    is_json = path.endswith(".json") or (path == "-" and raw.lstrip().startswith("{"))
    data = json.loads(raw) if is_json else {"body": raw}
    if not isinstance(data, dict):
        raise CardError("JSON 은 {\"title\": ..., \"body\": ...} 꼴이어야 합니다.")
    known = {"kind", "title", "lead", "body", "sections", "label", "image", "cta", "pill", "source"}
    unknown = set(data) - known
    if unknown:
        raise CardError(f"모르는 JSON 항목: {', '.join(sorted(unknown))}. 쓸 수 있는 항목: {', '.join(sorted(known))}")
    if data.get("image") and path != "-":
        data["image"] = str(Path(path).resolve().parent / data["image"])
    for key in ("kind", "title", "image"):
        if getattr(args, key):
            data[key] = getattr(args, key)
    return data


def prepare(data):
    warnings = []

    def get(key, default=""):
        value = data.get(key)
        return clean(str(default if value is None else value), warnings)

    kind = data.get("kind") or "thread"
    if kind not in DEFAULTS:
        raise CardError(f"kind 는 thread 또는 blog 입니다: {kind}")
    title, body = get("title"), get("body")
    if not title:  # 제목이 없으면 첫 줄이 제목
        title, _, body = body.partition("\n")
        title = re.sub(r"^#+ ", "", title)
    sections = parse_body(body)
    for s in data.get("sections") or []:
        parsed = parse_body(clean(str(s.get("body", "")), warnings))
        sections.append(Section(clean(str(s.get("heading", "")), warnings),
                                clean(str(s.get("tag", "")), warnings),
                                [b for p in parsed for b in p.blocks]))
    if not title:
        raise CardError("제목이 없습니다.")
    if not sections:
        raise CardError("본문이 없습니다.")
    spec = {k: get(k, DEFAULTS[kind].get(k, "")) for k in ("label", "cta", "pill", "source", "lead")}
    spec.update(title=title, sections=sections, image=data.get("image"), warnings=warnings)
    if not spec["lead"]:
        take_lead(spec)
    return spec


def take_lead(spec):
    """본문 첫 문단이 짧으면 표지로 옮긴다. 뒤에 다른 내용이 남을 때만."""
    first = spec["sections"][0]
    if first.heading:
        return
    n = 1
    while n < len(first.blocks) and first.blocks[n].tight:
        n += 1
    para = first.blocks[:n]
    if any(b.kind != "para" for b in para) or (n == len(first.blocks) and len(spec["sections"]) == 1):
        return
    lead = "\n".join(b.text for b in para)
    if len(lead_lines(lead)) <= 5:
        spec["lead"] = lead
        first.blocks = first.blocks[n:]
        if not first.blocks:
            spec["sections"].pop(0)


def lead_lines(lead):
    return [ln for part in lead.split("\n") for ln in wrap_tidy(part, font(42), TEXT_W)]


# ---------- 배치 ----------

@dataclass
class Item:
    """세로로 쌓이는 한 덩어리. 카드 경계에서 쪼개지 않는다."""
    lines: list
    size: int
    gap: int  # 위 간격
    kind: str = "para"
    marker: str = ""
    strong: bool = False
    tag: str = ""

    @property
    def weight(self):
        return BOLD if self.kind == "heading" or self.strong else REGULAR

    @property
    def line_h(self):
        return round(self.size * (1.3 if self.kind == "heading" else 1.45))

    @property
    def height(self):
        return self.line_h * len(self.lines) + (56 if self.tag else 0)


def indent(block, size):
    if block.kind == "number":
        return math.ceil(width(block.marker + " ", font(size, BOLD)))
    return {"check": round(size * 1.4), "bullet": round(size * 0.75)}.get(block.kind, 0)


def section_items(sec, size):
    items = []
    if sec.heading:
        hs = max(54, size + 8)
        items.append(Item(wrap_even(sec.heading, font(hs, BOLD), TEXT_W), hs, round(size * 1.6), "heading", tag=sec.tag))
    for i, b in enumerate(sec.blocks):
        f = font(size, BOLD if b.strong else REGULAR)
        lines = wrap_tidy(b.text, f, TEXT_W - indent(b, size))
        gap = round(size * (0.25 if b.tight else 0.55 if b.kind != "para" and i and sec.blocks[i - 1].kind == b.kind else 0.8))
        items.append(Item(lines, size, gap, b.kind, b.marker, b.strong))
    return items


def split_tall(item, max_h):
    """카드 한 장보다 긴 문단만 줄 단위로 나눈다."""
    per = max_h // item.line_h
    if len(item.lines) <= per:
        return [item]
    parts = math.ceil(len(item.lines) / per)
    step = math.ceil(len(item.lines) / parts)
    return [Item(item.lines[i:i + step], item.size, item.gap, item.kind, item.marker if i == 0 else "", item.strong)
            for i in range(0, len(item.lines), step)]


def stack_height(items):
    return sum(it.height + (it.gap if k else 0) for k, it in enumerate(items))


def pack(items, max_h):
    """가장 적은 장수로 나누되, 분량이 고르고 목록이 덜 끊기는 자리를 고른다."""
    # best[i] = 앞의 i 개를 담는 (장수, 모양 점수, 직전 경계)
    best = [(0, 0.0, 0)] + [None] * len(items)
    for end in range(1, len(items) + 1):
        if items[end - 1].kind == "heading" and end < len(items):
            continue  # 소제목만 카드 맨 아래에 남기지 않는다
        for start in range(end - 1, -1, -1):
            h = stack_height(items[start:end])
            if h > max_h:
                break
            if best[start] is None:
                continue
            count, cost, _ = best[start]
            splits_list = start and items[start].kind != "para" and items[start].kind == items[start - 1].kind
            trial = (count + 1, cost + (h / max_h) ** 2 + (0.3 if splits_list else 0), start)
            if best[end] is None or trial < best[end]:
                best[end] = trial
    if best[-1] is None:
        return None
    cards, end = [], len(items)
    while end:
        start = best[end][2]
        cards.insert(0, items[start:end])
        end = start
    return cards


def layout(sections, budget):
    """읽기 좋은 배치부터 시도한다: 소제목마다 새 카드 → 이어 쓰기 → 글자 줄이기."""
    top = 150
    max_h = BODY_BOTTOM - top
    for sizes, flow in ((range(50, 41, -2), False), (range(46, 35, -2), True)):
        for size in sizes:
            groups = [section_items(s, size) for s in sections]
            if flow:
                groups = [[it for g in groups for it in g]]
            cards = []
            for g in groups:
                g = [p for it in g for p in split_tall(it, max_h - 260)]
                packed = pack(g, max_h)
                if packed is None:
                    break
                cards += packed
            else:
                if len(cards) <= budget:
                    return cards
    raise CardError(f"글이 너무 길어 본문 카드 {budget}장에 들어가지 않습니다. 글을 줄이거나 --max-cards 를 늘려 주세요.")


# ---------- 그리기 ----------

class Card:
    def __init__(self, bg):
        self.img = Image.new("RGB", (W, H), bg)
        self.d = ImageDraw.Draw(self.img)

    def text(self, xy, s, size, weight=REGULAR, fill=INK, anchor="ls"):
        f = font(size, weight)
        l, t, r, b = self.d.textbbox(xy, s, font=f, anchor=anchor)
        if l < 0 or t < 0 or r > W or b > H:
            raise CardError(f"글자가 카드 밖으로 나갑니다: {s}")
        self.d.text(xy, s, font=f, fill=fill, anchor=anchor)

    def lines(self, x, top, lines, size, weight=REGULAR, fill=INK, lead=1.45, anchor="ls"):
        lh = round(size * lead)
        for i, ln in enumerate(lines):
            self.text((x, top + lh * i + round(lh / 2 + size * 0.36)), ln, size, weight, fill, anchor)
        return top + lh * len(lines)

    def scribble(self, x0, x1, y, w=5):
        """손으로 두 번 그은 듯한 밑줄."""
        n = max(4, int((x1 - x0) // 30))
        for dy, phase in ((0, 0), (5, 2)):
            pts = [(x0 + (x1 - x0) * i / n, y + dy + 2.5 * math.sin(i * 1.9 + phase)) for i in range(n + 1)]
            self.d.line(pts, fill=ORANGE, width=w, joint="curve")

    def page_no(self, i, n, cy, h=48):
        s = f"{i}/{n}"
        w = max(h, width(s, font(26, MEDIUM)) + 22)
        x1 = 1018
        self.d.rounded_rectangle((x1 - w, cy - h / 2, x1, cy + h / 2), h / 2, fill=ORANGE)
        self.text((x1 - w / 2, cy + 9), s, 26, MEDIUM, WHITE, "ms")

    def pill(self, s, x, y, size, h, fill=None, outline=None, color=WHITE):
        w = width(s, font(size, BOLD)) + h
        if x + w > RIGHT:
            raise CardError(f"말풍선 문구가 너무 깁니다: {s}")
        self.d.rounded_rectangle((x, y, x + w, y + h), h / 2, fill=fill, outline=outline, width=3)
        self.text((x + h / 2, y + h / 2 + size * 0.36), s, size, BOLD, color)


def fit_title(title, sizes, max_lines, weight=BOLD):
    for size in sizes:
        lines = [ln for part in title.split("\n") for ln in wrap_even(part, font(size, weight), TEXT_W)]
        if len(lines) <= max_lines:
            return lines, size
    raise CardError(f"제목이 너무 깁니다({len(title)}자). 줄여 주세요.")


def draw_cover(spec, n):
    c = Card(CREAM)
    lead = lead_lines(spec["lead"]) if spec["lead"] else []
    if spec["image"]:
        # 기존 카드와 같은 꼴: 위에 그림, 아래에 제목
        split = 810 if len(lead) <= 3 else 700
        with Image.open(spec["image"]) as im:
            photo = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (W, split), Image.LANCZOS)
        c.img.paste(photo, (0, 0))
        c.pill(spec["label"], 30, split - 58, 24, 44, fill=NAVY)
        lines, size = fit_title(spec["title"], range(54, 39, -2), 3)
        total = round(size * 1.3) * len(lines) + (20 + 61 * len(lead) if lead else 0)
        y = split + (H - split - total) / 2
        y = c.lines(LEFT, y, lines, size, BOLD, NAVY, 1.3)
    else:
        split = 810
        c.d.rectangle((0, 0, W, split), fill=NAVY)
        c.pill(spec["label"], LEFT, 120, 28, 56, outline=ORANGE, color=ORANGE)
        lines, size = fit_title(spec["title"], range(92, 55, -4), 5)
        y = c.lines(LEFT, 176 + (split - 176 - round(size * 1.3) * len(lines)) / 2 - 20, lines, size, BOLD, WHITE, 1.3)
        c.scribble(LEFT, LEFT + min(260, width(lines[-1], font(size, BOLD))), y + 24, 6)
        y = split + (H - split - 61 * len(lead)) / 2 - 20
    if lead:
        c.lines(LEFT, y + (20 if spec["image"] else 0), lead, 42)
    c.page_no(1, n, 50)
    return c.img


def draw_body(spec, items, i, n, last):
    c = Card(CREAM)
    c.d.rectangle((0, 0, W, 65), fill=NAVY)
    c.text((50, 42), spec["label"], 26, MEDIUM, WHITE)
    c.page_no(i, n, 33, 44)
    y = 150
    for k, it in enumerate(items):
        y += it.gap if k else 0
        if it.tag:
            c.text((LEFT, y + 24), it.tag, 26, BOLD, ORANGE)
            c.scribble(LEFT, LEFT + width(it.tag, font(26, BOLD)), y + 36, 4)
            y += 56
        ind = indent(it, it.size) if it.kind != "heading" else 0
        if it.strong:
            for j, ln in enumerate(it.lines):
                x = LEFT + ind
                c.d.rectangle((x - 8, y + it.line_h * j + 4, x + width(ln, font(it.size, BOLD)) + 8,
                               y + it.line_h * (j + 1) - 4), fill=MARK)
        mid = y + it.line_h / 2
        if it.kind == "bullet":
            c.d.ellipse((LEFT + 4, mid - 7, LEFT + 18, mid + 7), fill=ORANGE)
        elif it.kind == "check":
            s = it.size * 0.42
            x = LEFT + s
            c.d.rounded_rectangle((x - s, mid - s, x + s, mid + s), 5, outline=ORANGE, width=4)
            c.d.line([(x - s * .5, mid), (x - s * .1, mid + s * .45), (x + s * .6, mid - s * .5)], fill=ORANGE, width=5, joint="curve")
        elif it.kind == "number" and it.marker:
            c.text((LEFT, mid + it.size * 0.36), it.marker, it.size, BOLD, ORANGE)
        heading = it.kind == "heading"
        y = c.lines(LEFT + ind, y, it.lines, it.size, it.weight, NAVY if heading else INK, 1.3 if heading else 1.45)
    if y > BODY_BOTTOM + 1:
        raise CardError("본문이 카드 아래로 넘칩니다.")
    if last and not spec["cta"]:
        if spec["pill"]:
            c.pill(spec["pill"], LEFT, 1220, 29, 60, outline=ORANGE, color=ORANGE)
        if spec["source"]:
            draw_source(c, spec["source"], 1296)
    return c.img


def draw_source(c, source, y):
    lines = wrap("출처: " + source, font(24), TEXT_W)
    if y + 35 * len(lines) > H - (60 if y < 1290 else 0) + 1:
        raise CardError("출처 문구가 너무 깁니다.")
    c.lines(LEFT, y, lines, 24, fill=GRAY)


def draw_cta(spec, n):
    c = Card(WHITE)
    c.d.rectangle((0, 0, W, 90), fill=NAVY)
    c.text((60, 56), "JOB지도사 김항기코치", 34, MEDIUM, WHITE)
    c.page_no(n, n, 45, 56)
    lines, size = fit_title(spec["title"], range(56, 39, -2), 4)
    c.lines(LEFT, 160, lines, size, BOLD, NAVY, 1.3)
    c.d.rounded_rectangle((LEFT, 480, RIGHT, 950), 30, fill=ORANGE)
    c.text((W / 2, 625), "프로필 링크 →", 46, MEDIUM, WHITE, "ms")
    cta, size = fit_title(spec["cta"], range(60, 39, -2), 1)
    if width(cta[0], font(size, BOLD)) > TEXT_W - 80:
        raise CardError("cta 문구가 너무 깁니다.")
    c.text((W / 2, 725), cta[0], size, BOLD, WHITE, "ms")
    c.d.polygon([(515, 870), (565, 870), (540, 907)], fill=WHITE)
    if spec["source"]:
        draw_source(c, spec["source"], 1000)
    c.d.rectangle((0, 1300, W, H), fill=NAVY)
    c.text((W / 2, 1334), HANDLE, 28, MEDIUM, WHITE, "ms")
    return c.img


def render(data, max_cards=10):
    """카드 이미지 목록과 경고 목록을 돌려준다."""
    spec = prepare(data)
    extra = 2 if spec["cta"] else 1
    if max_cards <= extra:
        raise CardError(f"--max-cards 는 {extra + 1} 이상이어야 합니다.")
    pages = layout(spec["sections"], max_cards - extra)
    n = len(pages) + extra
    images = [draw_cover(spec, n)]
    images += [draw_body(spec, p, i, n, i == len(pages) + 1) for i, p in enumerate(pages, 2)]
    if spec["cta"]:
        images.append(draw_cta(spec, n))
    return images, spec["warnings"]


def save(images, out):
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("slide_*.png"):  # 이전 실행의 남은 장이 섞이지 않게
        old.unlink()
    paths = []
    for i, im in enumerate(images, 1):
        paths.append(out / f"slide_{i}.png")
        im.save(paths[-1], optimize=True)
    return paths


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # 윈도우 콘솔에서 한글이 깨지지 않게
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="제목과 본문으로 인스타그램 카드(1080x1350)를 만듭니다.")
    ap.add_argument("input", help="글(.txt, .md) 또는 .json 파일. '-' 는 표준 입력")
    ap.add_argument("-o", "--out", required=True, type=Path, help="PNG 를 저장할 폴더 (안에 있던 slide_*.png 는 지움)")
    ap.add_argument("--title", help="제목. 없으면 글의 첫 줄")
    ap.add_argument("--kind", choices=sorted(DEFAULTS), help="thread(기본) 또는 blog(마지막에 프로필 링크 카드 추가)")
    ap.add_argument("--image", help="표지 그림 파일")
    ap.add_argument("--max-cards", type=int, default=10, help="표지를 포함한 최대 장수 (기본 10)")
    args = ap.parse_args(argv)
    try:
        images, warnings = render(load(args.input, args), args.max_cards)
        paths = save(images, args.out)
    except (CardError, OSError, ValueError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    for w in warnings:
        print(f"주의: {w}", file=sys.stderr)
    for p in paths:
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
