#!/usr/bin/env python3
"""go/*.html 이동 페이지에 SNS 미리보기 정보(제목, 대표 이미지)를 채운다.

- 제목: index.html과 그 git 기록에 있는 링크 제목. 못 찾으면 지어내지 않고 목록으로 알린다.
- 이미지: media/ 에서 글 번호가 같은 폴더의 첫 장. 카드뉴스(slide_1.png)를 먼저 쓰고, 없으면
  만화(page_1.jpg)를 쓴다. _v2처럼 교체본이 있으면 가장 높은 판.
- 이동 주소와 파일 이름은 바꾸지 않는다. 쓰기 전에 모든 페이지에서 추가한 부분을 되돌려
  원본과 똑같은지 검사하고, 하나라도 다르면 아무 파일도 쓰지 않고 실패한다.

사용법: fill_go_previews.py [--check]   (--check: 검사와 보고만 하고 쓰지 않음)
"""
import argparse
import html
import re
import subprocess
import sys
from pathlib import Path

BASE_URL = "https://kimhanggi-bit.github.io/jobjidosa-sns-media"
SITE_NAME = "JOB지도사 김항기코치"
PLACEHOLDER = "<title>이동 중...</title>"
BEGIN, END = "<!-- preview:begin -->", "<!-- preview:end -->"
FIRST_SLIDES = ("slide_1.png", "page_1.jpg")
BLOCK_RE = re.compile(re.escape(BEGIN) + ".*?" + re.escape(END), re.S)
LINK_RE = re.compile(r"""<a href='[^']*/go/([0-9a-f]+)\.html'[^>]*>(.*?)</a>""")
TARGET_RES = (
    re.compile(r'http-equiv="refresh" content="0;url=([^"]+)"'),
    re.compile(r"location\.replace\('([^']+)'\)"),
    re.compile(r'<p><a href="([^"]+)"'),
)


def read(path):
    # newline="" : 줄바꿈까지 원본 그대로 보존한다.
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def load_titles(root):
    """{페이지 이름: 제목}. 최신 index.html을 우선하고, 없으면 최근 기록부터 찾는다."""
    log = subprocess.run(
        ["git", "log", "-p", "--format=", "--", "index.html"],
        cwd=root, check=True, capture_output=True, encoding="utf-8",
    ).stdout
    added = "\n".join(line[1:] for line in log.splitlines() if line.startswith("+"))
    titles = {}
    for name, title in LINK_RE.findall(read(root / "index.html") + "\n" + added):
        title = html.unescape(title).strip()
        if title:
            titles.setdefault(name, title)
    return titles


def find_image(root, post_id):
    """같은 글 번호 폴더의 첫 장 경로(저장소 기준). 없으면 None."""
    folders = []
    for folder in (root / "media").glob(f"*_{post_id}*"):
        m = re.search(rf"_{post_id}(?:_v(\d+))?$", folder.name)
        if m:
            folders.append((int(m[1] or 1), folder))
    folders.sort(reverse=True)
    for name in FIRST_SLIDES:
        for _, folder in folders:
            if (folder / name).is_file():
                return f"media/{folder.name}/{name}"
    return None


def targets(page):
    """이동 주소 세 곳(meta refresh, script, 링크). 모두 있고 서로 같아야 한다."""
    found = [r.findall(page) for r in TARGET_RES]
    urls = {html.unescape(u) for group in found for u in group}
    if any(len(group) != 1 for group in found) or len(urls) != 1:
        raise ValueError("이동 주소를 확인할 수 없음")
    return urls.pop()


def restore(page):
    """채운 부분을 원래의 제목 자리로 되돌린다."""
    return BLOCK_RE.sub(lambda _: PLACEHOLDER, page)


def build_block(name, title, image):
    def tag(attr, key, value):
        return f'<meta {attr}="{key}" content="{html.escape(value)}">'

    lines = [
        BEGIN,
        f"<title>{html.escape(title)}</title>",
        tag("property", "og:type", "article"),
        tag("property", "og:site_name", SITE_NAME),
        tag("property", "og:title", title),
        tag("property", "og:url", f"{BASE_URL}/go/{name}.html"),
    ]
    if image:
        lines.append(tag("property", "og:image", f"{BASE_URL}/{image}"))
        lines.append(tag("name", "twitter:card", "summary_large_image"))
    lines.append(END)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="검사와 보고만 하고 쓰지 않음")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    root = args.root

    titles = load_titles(root)
    pages = sorted((root / "go").glob("*.html"))
    output, errors, no_title, no_image = {}, [], [], []
    for path in pages:
        page = read(path)
        original = restore(page)
        try:
            target = targets(page)
            if original.count(PLACEHOLDER) != 1:
                raise ValueError("제목 자리를 찾을 수 없음")
        except ValueError as e:
            errors.append(f"{path.name}: {e}")
            continue
        post_id = re.search(r"(\d+)/?$", target)
        image = find_image(root, post_id[1]) if post_id else None
        title = titles.get(path.stem)
        if not title:
            no_title.append(f"{path.name} -> {target}")
            continue
        if not image:
            no_image.append(f"{path.name} -> {target} ({title})")
        filled = original.replace(PLACEHOLDER, build_block(path.stem, title, image))
        if restore(filled) != original or targets(filled) != target:
            errors.append(f"{path.name}: 채운 뒤 원본과 달라짐")
            continue
        output[path] = (page, filled)

    changed = [p for p, (before, after) in output.items() if before != after]
    print(f"전체 {len(pages)}, 제목 채움 {len(output)}, 그중 이미지 있음 {len(output) - len(no_image)}, "
          f"이번에 바뀜 {len(changed)}")
    for label, items in (("제목을 못 찾음", no_title), ("이미지 없음", no_image), ("오류", errors)):
        print(f"\n{label} {len(items)}")
        for item in items:
            print(f"  {item}")
    if errors:
        print("\n오류가 있어 아무 파일도 쓰지 않았습니다.")
        return 1
    if not args.check:
        for path in changed:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(output[path][1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
