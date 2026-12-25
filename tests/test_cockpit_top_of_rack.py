"""Nano then Muse Glimmer lead Now and Lanes. Check the order, badges, icons and card art in the page sources."""
import hashlib
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "dashboard" / "static"
BASE = (STATIC / "js" / "base.js").read_text(encoding="utf-8")
NOW = (STATIC / "js" / "now.js").read_text(encoding="utf-8")
LANES = (STATIC / "js" / "lanes.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "cockpit.css").read_text(encoding="utf-8")
LOGOS = STATIC / "img" / "logos"
META_SHA = "a85c62d12017c3f0cf46d8853ea8c25c857c3d5d90cd121720c38ef2c1b9f8e5"
MUSE_SHA = "6e084b22362a8085865a113d48cda4e28725bc0b846bb9cfd131d527dc30deca"


def js_set(src, name):
    """The members of `const NAME = new Set([...]);`, or None when the page has no such set."""
    m = re.search(rf"^const {name} = new Set\(\[([^\]]*)\]\);", src, re.M)
    return {x.strip() for x in m.group(1).split(",") if x.strip()} if m else None


def soons():
    """The Now view's cards to come, as its SOONS table writes them."""
    m = re.search(r"^const SOONS = \[(.*?)^\];", NOW, re.M | re.S)
    return m.group(1) if m else ""


class TopOfTheRack(unittest.TestCase):
    def test_muse_follows_the_nano_then_the_two_qwen4_lanes_deepseek_and_cyber_frost(self):
        units = re.search(r"^const LANE_UNITS = \[([^\]]*)\]", BASE, re.M).group(1).split(", ")
        self.assertEqual(units[:6], ["MISTRAL_5_NANO_UNIT", "MUSE_GLIMMER_UNIT", "QWEN4_35B_UNIT", "QWEN4_35B_FP8_UNIT", "DEEPSEEK_V41_UNIT", "CYBER_FROST_35B_UNIT"])
        self.assertEqual(len(units), len(set(units)), "a lane listed twice")

    def test_nano_and_muse_are_new_and_deepseek_keeps_both_badges(self):
        self.assertEqual(js_set(BASE, "NEW_LANES"), {"MISTRAL_5_NANO_UNIT", "MUSE_GLIMMER_UNIT", "DEEPSEEK_V41_UNIT"})
        self.assertEqual(js_set(BASE, "BETA_LANES"), {"DEEPSEEK_V41_UNIT"})
        # both views draw a card's pills from one place, New before Beta
        self.assertIn("lanePills(unit)", NOW)
        self.assertIn("lanePills(unit)", LANES)
        body = BASE[BASE.index("function lanePills("):]
        body = body[:body.index("\n}\n")]
        self.assertLess(body.index("newPill()"), body.index("betaPill()"))

    def test_qwens_art_stays_behind_qwen4s_card_alone(self):
        self.assertEqual(js_set(BASE, "ART_LANES"), {"QWEN4_35B_UNIT"})
        for name, src in (("now.js", NOW), ("lanes.js", LANES)):
            self.assertNotRegex(src, r"NEW_LANES\.has\(unit\)[^\n]*fresh", name)
            self.assertRegex(src, r"ART_LANES\.has\(unit\)[^\n]*fresh", name)

    def test_deepseeks_mark_is_its_whale(self):
        svg = (LOGOS / "deepseek.svg").read_text(encoding="utf-8")
        self.assertNotIn("<text", svg)                 # the DS badge drawn for v1.69.0
        self.assertIn('fill="#4D6BFE"', svg)           # DeepSeek's blue
        head = svg[:svg.index(">")]
        for attr in ("width=", "height=", "style="):
            self.assertNotIn(attr, head, "the stylesheet sizes a mark, as it sizes the others")
        self.assertEqual(hashlib.sha256(svg.encode()).hexdigest(),
                         "969557225378828fd7e2cd67ec71380751597bb9520fab33c8f9f24eeebff099")
        # where it comes from, and the sha256 of the file as its set publishes it
        notice = (LOGOS / "NOTICE.md").read_text(encoding="utf-8")
        self.assertIn("icons/deepseek-color.svg", notice)
        self.assertIn("deba5f98a5c1796e20fcac3149bcd7eb8a32f0bdd04d048819400b1f28bd1439", notice)

    def test_the_two_lanes_at_the_top_carry_their_models_icon(self):
        table = re.search(r"^const ICON_LANES = new Map\(\[(.*)\]\);$", BASE, re.M).group(1)
        icons = re.findall(r"\[(\w+), \{cls: '([a-z-]+)', spec: '[^']+'\}\]", table)
        self.assertEqual(icons, [("MISTRAL_5_NANO_UNIT", "icon-nano"), ("MUSE_GLIMMER_UNIT", "icon-muse")])
        # the lanes that carry one are the ones that open the rack: the card to come follows the last of them
        units = re.search(r"^const LANE_UNITS = \[([^\]]*)\]", BASE, re.M).group(1).split(", ")
        self.assertEqual([u for u, _ in icons], units[:len(icons)])
        for name, page in (("now.js", NOW), ("lanes.js", LANES)):
            self.assertRegex(page, r"ICON_LANES\.has\(unit\)[^\n]*with-icon[^\n]*ICON_LANES\.get\(unit\)\.cls", name)
        for cls, file in (("icon-nano", "m5-nano.svg"), ("icon-muse", "muse.svg")):
            self.assertRegex(CSS, rf'(?m)^\.{cls}\{{--icon:url\("/static/img/{re.escape(file)}"\); --glow:#')
            self.assertTrue((STATIC / "img" / file).is_file(), file)

    def test_metas_mark_and_muses_are_the_sets_own(self):
        for path, sha, notice, icon, published in (
                (LOGOS / "meta-models.svg", META_SHA, LOGOS / "NOTICE.md", "icons/meta-color.svg",
                 "adf9f2c1a646ccd3a37ca8c2e7e5985d64630cd633f4b95fba393d1d44e0578c"),
                (STATIC / "img" / "muse.svg", MUSE_SHA, STATIC / "img" / "NOTICE.md", "icons/muse-color.svg",
                 "c39c74b14ec4c5be771f75a45bf9d34c2e5fd99fe7aefedcb0fd409c3e6ac621")):
            svg = path.read_text(encoding="utf-8")
            self.assertNotIn("<text", svg, path.name)     # Meta's was a badge of the letters MM until v1.73.0
            head = svg[:svg.index(">")]
            for attr in ("width=", "height=", "style="):
                self.assertNotIn(attr, head, "the stylesheet sizes a mark, as it sizes the others")
            self.assertEqual(hashlib.sha256(svg.encode()).hexdigest(), sha, path.name)
            words = notice.read_text(encoding="utf-8")
            self.assertIn(icon, words)
            self.assertIn(published, words)

    def test_only_qwen4_27b_is_still_announced(self):
        block = soons()
        self.assertEqual(re.findall(r"title: '([^']+)'", block), ["Qwen4 27B"])
        self.assertRegex(block, r"maker: 'qwen', art: true, title: 'Qwen4 27B'")
        # each card follows the one before it, the first the last of the two lanes that open the rack
        self.assertRegex(NOW, r"SOON_BAYS\.forEach\(b => \{ if \(after\.nextSibling !== b\) rack\.insertBefore\(b, after\.nextSibling\); after = b; \}\)")

    def test_a_card_to_come_without_art_wears_none_of_qwens(self):
        # in every theme and at every width: the paper theme's rule outranks a plain .bay.soon.plain
        for sel in (r"\.bay\.soon\.plain, button\.bay\.soon\.plain:hover",
                    r":root\[data-theme=\"paper\"\] \.bay\.soon\.plain, :root\[data-theme=\"paper\"\] button\.bay\.soon\.plain:hover"):
            m = re.search(sel + r"\{([^}]*)\}", CSS)
            self.assertIsNotNone(m, sel)
            self.assertNotIn("qwen4-27b.webp", m.group(1))
            self.assertIn("background:var(--surface)", m.group(1).replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
