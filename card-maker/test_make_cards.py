import json
import tempfile
import unittest
from pathlib import Path

import make_cards as mc

HERE = Path(__file__).resolve().parent
SAMPLES = HERE / "samples"


def words(text):
    return "".join(text.split())


class CleanTest(unittest.TestCase):
    def test_special_spaces_become_plain_spaces(self):
        self.assertEqual(mc.clean("가\u00a0나\u3000다\u2009라\u200b마\ufeff", []), "가 나 다 라마")

    def test_every_output_character_is_in_the_font(self):
        out = mc.clean("면접 “답변” … → ① · 100%", [])
        self.assertTrue(all(ord(c) in mc.glyphs() for c in out))

    def test_emoji_is_dropped_with_warning(self):
        warnings = []
        self.assertEqual(mc.clean("축하 🎉❤️", warnings), "축하")
        self.assertEqual(len(warnings), 1)

    def test_other_missing_glyph_stops(self):
        with self.assertRaises(mc.CardError):
            mc.clean("สวัสดี", [])


class LayoutTest(unittest.TestCase):
    def test_no_text_is_lost_when_split(self):
        data = json.loads((SAMPLES / "blog.json").read_text(encoding="utf-8"))
        spec = mc.prepare(data)
        cards = mc.layout(spec["sections"], 8)
        self.assertLessEqual(len(cards), 8)
        drawn = spec["lead"] + "".join("".join(it.lines) for c in cards for it in c)
        source = data["body"].replace("## ", "").replace("- [ ] ", "").replace("\n- ", "\n")
        self.assertEqual(words(drawn), words(source))

    def test_long_word_stays_inside_width(self):
        f = mc.font(46)
        lines = mc.wrap("https://example.com/" + "a" * 200, f, mc.TEXT_W)
        self.assertTrue(all(mc.width(ln, f) <= mc.TEXT_W for ln in lines))

    def test_one_very_long_paragraph(self):
        images, _ = mc.render({"title": "긴 문단", "body": "취업 준비를 합니다. " * 120})
        self.assertGreater(len(images), 2)

    def test_too_long_text_stops_instead_of_cutting(self):
        with self.assertRaises(mc.CardError):
            mc.render({"title": "제목", "body": "취업 준비를 합니다. " * 2000})


class RunTest(unittest.TestCase):
    def test_size_and_stale_slides(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "slide_9.png").write_bytes(b"old")
            self.assertEqual(mc.main([str(SAMPLES / "thread.txt"), "-o", tmp]), 0)
            files = sorted(p.name for p in out.iterdir())
            self.assertEqual(files, ["slide_1.png", "slide_2.png"])
            with mc.Image.open(out / "slide_1.png") as im:
                self.assertEqual(im.size, (1080, 1350))


if __name__ == "__main__":
    unittest.main()
