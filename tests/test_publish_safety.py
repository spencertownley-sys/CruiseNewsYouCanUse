#!/usr/bin/env python3
"""Regression tests for the publishing pipeline (stdlib unittest only).

Run from the repo root:
    python3 -m unittest discover -s tests -v

Covers CRUISE-01: the Markdown source is written from untrusted news and social
content, so raw HTML must never be rendered and links may never use
javascript:, data:, vbscript: or other non-web schemes. Also checks that the
committed post pages still match what the generator produces.
"""

import json
import re
import sys
import unittest
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import publish_post as pp  # noqa: E402

PAYLOADS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "<svg onload=alert(1)>",
    '<iframe src="https://evil.example"></iframe>',
    '<div onclick="alert(1)">block html</div>',
    "<a href=\"javascript:alert(1)\">raw link</a>",
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](java&#x09;script:alert(1))",
    "[x](&#106;avascript:alert(1))",
    "[x](javascript&colon;alert(1))",
    "[x](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)",
    "[x](vbscript:msgbox(1))",
    "![img](javascript:alert(1))",
    "[ref link][r]\n\n[r]: javascript:alert(1)",
    "<javascript:alert(1)>",
    '[x](https://example.com){: onclick="alert(1)" }',
    '[x](https://example.com){: style="position:fixed;inset:0" }',
    '[x](https://example.com){: href="javascript:alert(1)" }',
    "<!-- hidden --><style>body{display:none}</style>",
]

ALLOWED_TAGS = {"p", "a", "strong", "em", "code", "pre", "ul", "ol", "li", "h1", "h2", "h3", "h4",
                "span", "br", "hr", "blockquote", "table", "thead", "tbody", "tr", "th", "td",
                "sup", "sub", "div", "abbr", "dl", "dt", "dd", "del", "ins", "img"}


class _Collector(HTMLParser):
    """Independent of publish_post's own checker: list every real tag/attr."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems = []

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED_TAGS:
            self.problems.append(f"tag <{tag}>")
        for name, val in attrs:
            val = re.sub(r"[\x00-\x20]+", "", unescape(val or "")).lower()
            if name.startswith("on") or name == "style":
                self.problems.append(f"attr {tag}[{name}]")
            if name in ("href", "src") and re.match(r"^[a-z][a-z0-9+.-]*:", val) \
                    and not val.startswith(("http:", "https:", "mailto:")):
                self.problems.append(f"url {tag}[{name}]={val[:30]}")

    handle_startendtag = handle_starttag

    def handle_comment(self, data):
        self.problems.append("comment")


class RenderSafetyTests(unittest.TestCase):
    def assert_clean(self, html, payload):
        col = _Collector()
        col.feed(html)
        col.close()
        self.assertEqual(col.problems, [], f"{payload!r} rendered unsafe HTML: {html!r}")
        pp.assert_safe_html(html)  # must not raise

    def test_payloads_are_neutralised(self):
        for payload in PAYLOADS:
            for text in (f"Lead text. {payload} Tail.", payload, f"- item {payload}", f"1. {payload}"):
                with self.subTest(text=text):
                    self.assert_clean(pp.render_markdown_block(text), text)

    def test_raw_html_is_shown_as_text(self):
        html = pp.render_markdown_block("Before <b>bold?</b> after")
        self.assertIn("&lt;b&gt;bold?&lt;/b&gt;", html)

    def test_safe_markdown_is_unchanged(self):
        html = pp.render_markdown_block(
            "[CCL] **Princess** news with a [source](https://example.com/a?b=1&c=2) and "
            "[mail](mailto:tips@example.com) and [rel](../posts/2026-10-01.html#top-3).")
        self.assertIn('<span class="ticker">CCL</span>', html)
        self.assertIn('<strong>Princess</strong>', html)
        self.assertIn('href="https://example.com/a?b=1&amp;c=2"', html)
        self.assertIn('href="mailto:tips@example.com"', html)
        self.assertIn('href="../posts/2026-10-01.html#top-3"', html)

    def test_tickers_not_styled_inside_code(self):
        html = pp.render_markdown_block("Use `[CCL]` literally, but [RCL] gets a badge.")
        self.assertIn("<code>[CCL]</code>", html)
        self.assertIn('<span class="ticker">RCL</span>', html)

    def test_nothing_new_marker(self):
        self.assertEqual(pp.render_markdown_block("Nothing new."), '<p class="nothing-new">Nothing new.</p>')

    def test_safe_url(self):
        for ok in ("https://a.example/x", "http://a.example", "mailto:a@b.c", "#frag", "/abs", "rel/path:x", "?q=1"):
            self.assertEqual(pp.safe_url(ok), ok)
        for bad in ("javascript:alert(1)", " JAVASCRIPT:x", "java\tscript:x", "java&#x0A;script:x",
                    "data:text/html,x", "vbscript:x", "file:///etc/passwd", "&#x6A;avascript:x"):
            self.assertIsNone(pp.safe_url(bad), bad)

    def test_assert_safe_html_fails_closed(self):
        for frag in ("<script>x</script>", '<a href="javascript:x">y</a>', '<p onclick="x">y</p>',
                     '<a href="java&#x09;script:x">y</a>', '<p style="color:red">x</p>'):
            with self.assertRaises(pp.UnsafeHTMLError, msg=frag):
                pp.assert_safe_html(frag)

    def test_whole_post_page_escapes_title_and_meta(self):
        src = ('# Cruise brief </title><script>alert(1)</script>\n'
               '*Covering "today" <b>x</b>*\n\n'
               '## Top 3\n1. A "quoted" <img src=x onerror=alert(1)> item [x](javascript:alert(1))\n\n'
               '## Section <script>alert(2)</script>\nBody.\n')
        parsed = pp.parse_source(src)
        entry = {"date": "2026-01-02", "display_date": "Friday, January 2, 2026",
                 "title": parsed["title"], "window": parsed["window"],
                 "excerpt": 'A "quoted" <img src=x onerror=alert(1)> item', "url": "posts/2026-01-02.html"}
        page = pp.render_post_page(entry, parsed)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x", page)
        self.assertNotIn("javascript:", page)
        self.assertNotRegex(page, r'content="[^"]*"quoted')
        # every JSON-LD block must stay valid JSON and must not break out of its <script>
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
            json.loads(block)
            self.assertNotIn("</", block)


class SocialUrlTests(unittest.TestCase):
    """CRUISE-02: social post URLs must be absolute https/http links."""

    def test_parse_url_rejects_non_web_schemes(self):
        import social_listening as sl
        for bad in ("javascript:alert(1)//x.com/a/status/1", "data:text/html,//bsky.app/profile/a/post/b",
                    "https://evil.example/?https://x.com/a/status/1", " vbscript:x//x.com/a/status/1"):
            self.assertEqual(sl.parse_url(bad), (None, None, None), bad)
        self.assertEqual(sl.parse_url("https://x.com/someone/status/123"), ("x", "someone", "123"))
        self.assertFalse(sl.is_web_url("javascript:alert(1)"))
        self.assertTrue(sl.is_web_url("https://bsky.app/profile/a/post/b"))


class CommittedOutputTests(unittest.TestCase):
    """The committed post pages must equal what the generator renders now, so
    template changes are always wired into the generator, not hand edits."""

    def test_posts_match_generator(self):
        manifest = ROOT / "data" / "posts.json"
        if not manifest.exists():
            self.skipTest("no data/posts.json")
        entries = json.loads(manifest.read_text())
        for e in entries:
            page = ROOT / "posts" / f"{e['date']}.html"
            src = ROOT / "data" / f"{e['date']}.md"
            if not (page.exists() and src.exists()):
                continue
            with self.subTest(post=e["date"]):
                rendered = pp.render_post_page(e, pp.parse_source(src.read_text()))
                self.assertEqual(rendered, page.read_text(), f"posts/{e['date']}.html is out of date")


class PageStructureTests(unittest.TestCase):
    """Every public page parses, has one <h1>, a canonical and valid JSON-LD."""

    def test_pages(self):
        pages = [ROOT / "index.html", ROOT / "social.html"] + sorted((ROOT / "posts").glob("*.html")) \
            + sorted((ROOT / "social").glob("*.html"))
        for page in pages:
            if not page.exists():
                continue
            with self.subTest(page=page.name):
                html = page.read_text()
                HTMLParser().feed(html)
                self.assertEqual(len(re.findall(r"<h1[\s>]", html)), 1, "exactly one <h1>")
                self.assertRegex(html, r'<link rel="canonical" href="https://[^"]+">')
                self.assertRegex(html, r'<meta property="og:image" content="https://[^"]+">')
                for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
                    json.loads(block)

    def test_feed_and_sitemap_parse(self):
        import xml.dom.minidom
        for name in ("feed.xml", "sitemap.xml"):
            path = ROOT / name
            if path.exists():
                xml.dom.minidom.parse(str(path))


if __name__ == "__main__":
    unittest.main()
