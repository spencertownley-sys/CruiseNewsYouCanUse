#!/usr/bin/env python3
"""Accessibility checks on the generated pages (stdlib unittest only).

Run from the repo root:
    python3 -m unittest discover -s tests -v

Every page built from PAGE_TEMPLATE has a skip link to <main id="main"> and a
labelled main nav; podcast-source.html has a <main> landmark; every
horizontally scrolling table on the Social Pulse pages is a focusable, named
region (so keyboard users can scroll it); every <img> has an alt attribute.
"""

import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import publish_post as pp  # noqa: E402


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def tags(html):
    p = _Tags()
    p.feed(html)
    return p.tags


def site_pages():
    pages = [ROOT / "index.html", ROOT / "social.html", ROOT / "404.html"]
    pages += sorted((ROOT / "posts").glob("*.html")) + sorted((ROOT / "social").glob("*.html"))
    return [p for p in pages if p.exists()]


class TemplateTests(unittest.TestCase):
    def test_page_template_has_skip_link_and_main_target(self):
        t = pp.PAGE_TEMPLATE
        self.assertIn('<a class="skip-link" href="#main">', t)
        self.assertIn('<main id="main">', t)
        self.assertLess(t.index("skip-link"), t.index("<header"), "skip link comes first")

    def test_podcast_source_has_main(self):
        html = pp.PODCAST_SOURCE_TEMPLATE
        self.assertIn("<main>", html)
        self.assertIn("</main>", html)


class GeneratedPageTests(unittest.TestCase):
    def test_skip_link_main_and_nav(self):
        for page in site_pages():
            with self.subTest(page=page.name):
                t = tags(page.read_text())
                mains = [a for tag, a in t if tag == "main"]
                self.assertEqual(len(mains), 1, "one <main>")
                self.assertEqual(mains[0].get("id"), "main")
                self.assertEqual(t[0][0], "html")
                links = [a for tag, a in t if tag == "a"]
                self.assertTrue(links and links[0].get("href") == "#main", "first link is the skip link")
                navs = [a for tag, a in t if tag == "nav"]
                self.assertTrue(all(n.get("aria-label") for n in navs), "every <nav> is labelled")

    def test_images_have_alt(self):
        for page in site_pages() + [ROOT / "podcast-source.html"]:
            if not page.exists():
                continue
            with self.subTest(page=page.name):
                missing = [a.get("src") for tag, a in tags(page.read_text()) if tag == "img" and "alt" not in a]
                self.assertEqual(missing, [])

    def test_scrolling_tables_are_focusable_regions(self):
        social = [ROOT / "social.html"] + sorted((ROOT / "social").glob("*.html"))
        for page in social:
            if not page.exists():
                continue
            with self.subTest(page=page.name):
                for tag, a in tags(page.read_text()):
                    if tag == "div" and "table-wrap" in (a.get("class") or "").split():
                        self.assertEqual(a.get("tabindex"), "0")
                        self.assertEqual(a.get("role"), "region")
                        self.assertTrue(a.get("aria-label"))

    def test_podcast_source_page(self):
        page = ROOT / "podcast-source.html"
        if not page.exists():
            self.skipTest("no podcast-source.html")
        html = page.read_text()
        self.assertEqual(len(re.findall(r"<main[\s>]", html)), 1)


if __name__ == "__main__":
    unittest.main()
