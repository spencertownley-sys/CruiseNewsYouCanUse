#!/usr/bin/env python3
"""
Publish a new post to the Cruise News You Can Use blog.

Usage:
    python3 scripts/publish_post.py --md data/2026-10-01.md

Expects a Markdown source file shaped like:

    # Cruise brief — Thu Oct 1, 2026
    *Covering roughly Wed Sep 30 - Thu Oct 1, 2026*

    ## Top 3
    1. First headline...
    2. Second headline...
    3. Third headline...

    ## Carnival Corp & brands

    ### Carnival Cruise Line
    Nothing new.

    ### Princess
    [CCL] Some paragraph of news with a [markdown link](https://example.com).

    ## Watch next
    Upcoming earnings, ship deliveries, etc.

Rules for the source file:
  - The first line MUST be an H1 (`# ...`) — this becomes the post title.
  - An optional italic line right after the H1 becomes the "window" subtitle.
  - A `## Top 3` section (numbered list) is pulled out into a highlighted box.
  - A `## Watch next` section (if present) is pulled out into a highlighted
    box at the end, and excluded from the main body.
  - Every other `##`/`###` section is rendered as the article body, in order.
  - Ticker symbols written as `[CCL]` (not followed by a `(`, i.e. not a
    markdown link) are automatically styled as little badges.
  - Regenerates posts/<date>.html, data/posts.json, data/search.json (the
    full-text search index, rebuilt from every data/*.md file), and index.html.
    This script only writes files — it does not run git. Commit and push
    the result yourself (or let the caller script do it).
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from html import unescape as html_unescape
from html.parser import HTMLParser
from xml.sax.saxutils import escape

try:
    import markdown as md
    from markdown.treeprocessors import Treeprocessor
except ImportError:
    sys.exit("The 'markdown' package is required: pip install markdown --break-system-packages")

ROOT = Path(__file__).resolve().parent.parent
POSTS_DIR = ROOT / "posts"
DATA_DIR = ROOT / "data"
MANIFEST = DATA_DIR / "posts.json"

SITE_NAME = "Cruise News You Can Use"
SITE_TAGLINE = "Daily updates on the major cruise lines and the rest of the cruise world."
SITE_URL = "https://spencertownley-sys.github.io/CruiseNewsYouCanUse/"

OG_IMAGE = SITE_URL + "assets/og.jpg"
OG_IMAGE_ALT = f"{SITE_NAME}: daily cruise industry news"
FEED_FILE = ROOT / "feed.xml"
SITEMAP_FILE = ROOT / "sitemap.xml"
FEED_SIZE = 30

TICKER_RE = re.compile(r"\[([A-Z]{2,6})\](?!\()")


def load_manifest():
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text())
    return []


def save_manifest(entries):
    DATA_DIR.mkdir(exist_ok=True)
    MANIFEST.write_text(json.dumps(entries, indent=2) + "\n")


def no_em(text):
    """Site copy rule: no em dashes in meta tags, feeds or structured data."""
    text = re.sub(r"\s*\u2014\s*", ": ", str(text), count=1)
    return re.sub(r"\s*\u2014\s*", ", ", text)


def json_ld(data):
    """Serialise JSON-LD for an inline <script>, safe against </script> breakout."""
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    raw = raw.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return f'<script type="application/ld+json">\n{raw}\n</script>\n'


def head_tags(canonical, title, description, og_type="website", published=None, ld=None, robots=None):
    """Canonical, feed link, Open Graph, Twitter and optional JSON-LD tags for
    the <head>. Every page the generators write goes through this."""
    title, description = no_em(title), no_em(description)
    lines = []
    if robots:
        lines.append(f'<meta name="robots" content="{attr(robots)}">')
    if canonical:
        lines.append(f'<link rel="canonical" href="{attr(canonical)}">')
    lines += [
        f'<link rel="alternate" type="application/atom+xml" title="{attr(SITE_NAME)}" href="{SITE_URL}feed.xml">',
        f'<meta property="og:type" content="{og_type}">',
        f'<meta property="og:site_name" content="{attr(SITE_NAME)}">',
        f'<meta property="og:title" content="{attr(title)}">',
        f'<meta property="og:description" content="{attr(description)}">',
    ]
    if canonical:
        lines.append(f'<meta property="og:url" content="{attr(canonical)}">')
    lines += [
        f'<meta property="og:image" content="{OG_IMAGE}">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        f'<meta property="og:image:alt" content="{attr(OG_IMAGE_ALT)}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{attr(title)}">',
        f'<meta name="twitter:description" content="{attr(description)}">',
        f'<meta name="twitter:image" content="{OG_IMAGE}">',
    ]
    if published:
        lines.append(f'<meta property="article:published_time" content="{attr(published)}">')
    out = "\n".join(lines) + "\n"
    if ld:
        out += json_ld(ld)
    return out


def post_url(date_iso):
    return f"{SITE_URL}posts/{date_iso}.html"


def blog_posting_ld(entry, parsed):
    url = post_url(entry["date"])
    org = {"@type": "Organization", "name": SITE_NAME, "url": SITE_URL}
    return {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": no_em(parsed["title"])[:110],
        "description": no_em(entry.get("excerpt", parsed["title"])),
        "datePublished": entry["date"],
        "dateModified": entry["date"],
        "url": url,
        "mainEntityOfPage": {"@type": "WebPage", "@id": url},
        "image": [OG_IMAGE],
        "inLanguage": "en",
        "author": org,
        "publisher": org,
        "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": SITE_URL},
    }


def website_ld():
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": SITE_NAME,
        "url": SITE_URL,
        "description": SITE_TAGLINE,
        "inLanguage": "en",
        "potentialAction": {
            "@type": "SearchAction",
            "target": {"@type": "EntryPoint", "urlTemplate": SITE_URL + "index.html?q={search_term_string}"},
            "query-input": "required name=search_term_string",
        },
    }


def attr(text):
    """Escape text for use inside a double-quoted HTML attribute."""
    return escape(str(text), {'"': "&quot;"})


def style_tickers(text):
    return TICKER_RE.sub(r'<span class="ticker">\1</span>', text)


# --------------------------------------------------------------------------
# Untrusted-content safety
#
# The Markdown source is written by an automated routine from news and social
# content, so it is treated as untrusted. Raw HTML in it is escaped (shown as
# text, never rendered), links and images may only use http(s)/mailto or
# relative URLs, and event-handler / style attributes are dropped. A final
# check fails the publish if anything unsafe survives.
# --------------------------------------------------------------------------

SAFE_URL_SCHEMES = {"http", "https", "mailto"}
URL_ATTRS = {"href", "src", "cite", "action", "formaction", "poster", "background", "srcset", "xlink:href"}
SAFE_STYLE_RE = re.compile(r"^\s*text-align:\s*(left|right|center)\s*;?\s*$", re.I)
UNSAFE_TAGS = {"script", "style", "iframe", "frame", "frameset", "object", "embed", "applet", "form",
               "input", "button", "textarea", "select", "option", "link", "meta", "base", "svg", "math",
               "template", "noscript", "audio", "video", "source", "track", "portal"}
_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):")


def safe_url(url):
    """Return url unchanged if it is relative or uses an allowed scheme
    (http, https, mailto); otherwise None. javascript:, data:, vbscript: and
    every other scheme are rejected, including entity- or whitespace-obfuscated
    forms such as 'java&#x09;script:'."""
    if url is None:
        return None
    probe = html_unescape(str(url))
    probe = re.sub(r"[\x00-\x20\x7f-\x9f]+", "", probe).lower()
    m = _SCHEME_RE.match(probe)
    if m and m.group(1) not in SAFE_URL_SCHEMES:
        return None
    return url


class _SanitizeTree(Treeprocessor):
    """Last-pass cleanup of the element tree Markdown built: drop event
    handlers, non-alignment styles and unsafe URLs. (Raw HTML never reaches
    the tree because the raw-HTML processors are removed in _markdown().)"""

    def run(self, root):
        for el in root.iter():
            for attr in list(el.attrib):
                low = attr.lower()
                val = el.attrib[attr]
                if low.startswith("on") or low in ("srcdoc", "formaction"):
                    del el.attrib[attr]
                    _note_removed(f"{el.tag}[{attr}]")
                elif low == "style" and not SAFE_STYLE_RE.match(val):
                    del el.attrib[attr]
                    _note_removed(f"{el.tag}[style]")
                elif low in URL_ATTRS and safe_url(val) is None:
                    del el.attrib[attr]
                    _note_removed(f"{el.tag}[{attr}={val[:40]!r}]")
        return None


_REMOVED = []


def _note_removed(what):
    _REMOVED.append(what)
    print(f"publish_post: removed unsafe construct {what}", file=sys.stderr)


def _markdown():
    """A Markdown converter with raw HTML disabled: block and inline HTML in
    the source are escaped and shown as text instead of being passed through."""
    conv = md.Markdown(extensions=["extra"])
    if "html_block" in conv.preprocessors:
        conv.preprocessors.deregister("html_block")
    if "html" in conv.inlinePatterns:
        conv.inlinePatterns.deregister("html")
    conv.treeprocessors.register(_SanitizeTree(conv), "untrusted_sanitize", 0.5)
    return conv


class UnsafeHTMLError(ValueError):
    pass


class _SafetyCheck(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems = []

    def handle_starttag(self, tag, attrs):
        if tag in UNSAFE_TAGS:
            self.problems.append(f"<{tag}>")
        for name, val in attrs:
            low = name.lower()
            if low.startswith("on") or low in ("srcdoc", "formaction"):
                self.problems.append(f"{tag}[{name}]")
            elif low == "style" and not SAFE_STYLE_RE.match(val or ""):
                self.problems.append(f"{tag}[style]")
            elif low in URL_ATTRS and safe_url(val or "") is None:
                self.problems.append(f"{tag}[{name}]")

    handle_startendtag = handle_starttag

    def handle_comment(self, data):
        self.problems.append("<!-- comment -->")

    def handle_pi(self, data):
        self.problems.append("<?pi?>")

    def unknown_decl(self, data):
        self.problems.append("<!decl>")


def assert_safe_html(fragment):
    """Fail closed: raise if a rendered fragment still contains script-capable
    markup. Should never fire after sanitising; it guards the sanitiser."""
    chk = _SafetyCheck()
    chk.feed(fragment)
    chk.close()
    if chk.problems:
        raise UnsafeHTMLError("unsafe HTML in rendered post: " + ", ".join(sorted(set(chk.problems))))
    return fragment


def _style_tickers_html(html):
    """Badge `[CCL]` tickers in rendered HTML text (outside tags and code)."""
    out = []
    in_code = 0
    for part in re.split(r"(<[^>]*>)", html):
        if part.startswith("<"):
            tag = re.match(r"</?\s*([a-zA-Z0-9]+)", part)
            if tag and tag.group(1).lower() in ("code", "pre"):
                in_code += -1 if part.startswith("</") else 1
            out.append(part)
        elif in_code > 0:
            out.append(part)
        else:
            out.append(style_tickers(part))
    return "".join(out)


def split_sections(body_lines):
    """Split the markdown body (everything after the H1/subtitle) into a
    list of (heading_level, heading_text, content_lines) blocks, where
    content precedes the first heading goes under heading_text=None."""
    sections = []
    current_heading = None
    current_level = 0
    current_lines = []
    heading_re = re.compile(r"^(#{2,3})\s+(.*)$")
    for line in body_lines:
        m = heading_re.match(line)
        if m and len(m.group(1)) == 2:
            if current_heading is not None or current_lines:
                sections.append((current_level, current_heading, current_lines))
            current_level = 2
            current_heading = m.group(2).strip()
            current_lines = []
        else:
            current_lines.append(line)
    if current_heading is not None or current_lines:
        sections.append((current_level, current_heading, current_lines))
    return sections


def render_markdown_block(text):
    html = _markdown().convert(text)
    html = _style_tickers_html(html)
    # Flag "Nothing new" one-liners for italic muted styling.
    html = re.sub(
        r"<p>(Nothing new\.?)</p>",
        r'<p class="nothing-new">\1</p>',
        html,
    )
    return assert_safe_html(html)


def parse_source(md_text):
    lines = md_text.splitlines()
    if not lines or not lines[0].startswith("# "):
        sys.exit("Source markdown must start with an H1 title line, e.g. '# Cruise brief — ...'")
    title = lines[0][2:].strip()

    idx = 1
    window = ""
    # skip blank lines
    while idx < len(lines) and lines[idx].strip() == "":
        idx += 1
    if idx < len(lines) and lines[idx].strip().startswith("*") and lines[idx].strip().endswith("*"):
        window = lines[idx].strip().strip("*").strip()
        idx += 1

    rest = lines[idx:]
    sections = split_sections(rest)

    top3_html = ""
    watch_next_html = ""
    body_html_parts = []

    for level, heading, content_lines in sections:
        content = "\n".join(content_lines).strip()
        if heading is None:
            if content:
                body_html_parts.append(render_markdown_block(content))
            continue
        heading_lower = heading.lower()
        if heading_lower == "top 3":
            inner = render_markdown_block(content)
            top3_html = inner
        elif heading_lower == "watch next":
            watch_next_html = render_markdown_block(content)
        else:
            body_html_parts.append(f"<h2>{escape(heading)}</h2>")
            if content:
                body_html_parts.append(render_markdown_block(content))

    return {
        "title": title,
        "window": window,
        "top3_html": top3_html,
        "body_html": assert_safe_html(add_heading_anchors("\n".join(body_html_parts))),
        "watch_next_html": watch_next_html,
    }


def extract_date_from_title(title, fallback):
    # Try to find something like "Sep 30, 2026" or "October 1, 2026" in the title.
    for fmt_try in (r"([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})",):
        m = re.search(fmt_try, title)
        if m:
            for fmt in ("%b %d, %Y", "%B %d, %Y"):
                try:
                    return datetime.datetime.strptime(m.group(1), fmt).date()
                except ValueError:
                    continue
    return fallback


SEARCH_INDEX = DATA_DIR / "search.json"


def slugify(text):
    text = html_unescape(re.sub(r"<[^>]+>", "", text)).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "section"


def add_heading_anchors(html):
    """Give every <h2>/<h3> in the rendered body an id so search results
    can deep-link straight to a section."""
    seen = {}

    def repl(m):
        level, inner = m.group(1), m.group(2)
        base = slugify(inner)
        n = seen.get(base, 0)
        seen[base] = n + 1
        slug = base if n == 0 else f"{base}-{n + 1}"
        return f'<h{level} id="{slug}">{inner}</h{level}>'

    return re.sub(r"<h([23])>(.*?)</h\1>", repl, html, flags=re.S)


MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:[^)]+)\)")


def markdown_to_plain(text):
    text = MD_LINK_RE.sub(r"\1", text)          # keep link text, drop URL
    text = re.sub(r"[*_`#>]+", "", text)        # strip emphasis / heading marks
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def index_source(md_text, entry):
    """Break one post's markdown into searchable section records."""
    lines = md_text.splitlines()
    records = []
    h2 = None
    h3 = None
    buf = []

    def flush():
        if h2 is None and h3 is None:
            return  # preamble (the italic "covering" line) is not a section
        text = markdown_to_plain("\n".join(buf))
        if not text:
            return
        heading = " / ".join(h for h in (h2, h3) if h)
        anchor = slugify(h3 or h2 or "")
        records.append({
            "date": entry["date"],
            "display_date": entry["display_date"],
            "title": entry["title"],
            "url": entry["url"] + (f"#{anchor}" if anchor else ""),
            "section": heading,
            "text": text,
        })

    for line in lines[1:]:  # skip H1
        m = re.match(r"^(#{2,3})\s+(.*)$", line)
        if m:
            flush()
            buf = []
            if len(m.group(1)) == 2:
                h2, h3 = m.group(2).strip(), None
            else:
                h3 = m.group(2).strip()
        else:
            buf.append(line)
    flush()
    return records


def rebuild_search_index(entries):
    """Rebuild data/search.json from every data/<date>.md so the index is
    always complete, even if an earlier run was interrupted."""
    by_date = {e["date"]: e for e in entries}
    records = []
    for md_file in sorted(DATA_DIR.glob("????-??-??.md"), reverse=True):
        entry = by_date.get(md_file.stem)
        if not entry:
            continue
        records.extend(index_source(md_file.read_text(), entry))
    SEARCH_INDEX.write_text(json.dumps(records, ensure_ascii=False) + "\n")
    return len(records)


PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{page_title}</title>
<meta name="description" content="{meta_description}">
{head_extra}<link rel="stylesheet" href="{asset_prefix}assets/style.css">
<link rel="icon" href="{asset_prefix}favicon.ico" sizes="16x16 32x32 48x48">
<link rel="icon" href="{asset_prefix}assets/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="{asset_prefix}assets/apple-touch-icon.png">
<link rel="manifest" href="{asset_prefix}assets/site.webmanifest">
<meta name="theme-color" content="#0b2a3f">
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
<header class="site-header">
  <div class="site-header-inner">
    <div class="site-brand">
      <span class="wave" aria-hidden="true">🌊</span>
      <p class="site-title"><a href="{asset_prefix}index.html">{site_name}</a></p>
    </div>
    <p class="site-tagline">{site_tagline}</p>
    <nav class="site-nav" aria-label="Main">
      <a href="{asset_prefix}index.html">Home</a>
      <a href="{asset_prefix}index.html#search">Search</a>
      <a href="{asset_prefix}social.html">Social Pulse</a>
      <a href="{asset_prefix}podcast.html">Podcast</a>
      <a href="https://github.com/spencertownley-sys/CruiseNewsYouCanUse">About this brief</a>
    </nav>
  </div>
</header>
<main id="main">
{content}
</main>
<footer class="site-footer">
  <p>{site_name} &mdash; a daily digest for cruise-industry watchers. Sources linked throughout.</p>
</footer>
</body>
</html>
"""


def podcast_player(date_iso, prefix=""):
    """Audio player for the day's episode, if make_podcast.py has produced one."""
    if not (ROOT / "podcast" / f"{date_iso}.mp3").exists():
        return ""
    return f"""<div class="episode-player">
  <p class="episode-label">Listen to this brief as a 5-minute podcast &middot; <a href="{prefix}podcast.html">All episodes</a></p>
  <audio controls preload="none" src="{prefix}podcast/{date_iso}.mp3"></audio>
</div>"""


def render_post_page(entry, parsed):
    top3_block = ""
    if parsed["top3_html"]:
        top3_block = f"""<div class="top-stories" id="top-3">
  <h2>Top 3</h2>
  {parsed['top3_html']}
</div>"""

    watch_block = ""
    if parsed["watch_next_html"]:
        watch_block = f"""<div class="watch-next" id="watch-next">
  <h2>Watch next</h2>
  {parsed['watch_next_html']}
</div>"""

    window_html = f'<p class="post-window">{escape(parsed["window"])}</p>' if parsed["window"] else ""

    content = f"""<a class="back-link" href="../index.html">&larr; All posts</a>
<article>
  <div class="post-header">
    <p class="post-date"><time datetime="{entry['date']}">{entry['display_date']}</time></p>
    <h1>{escape(parsed['title'])}</h1>
    {window_html}
  </div>
  {podcast_player(entry['date'], "../")}
  {top3_block}
  <div class="post-body">
  {parsed['body_html']}
  </div>
  {watch_block}
</article>"""

    return PAGE_TEMPLATE.format(
        page_title=escape(f"{parsed['title']} — {SITE_NAME}"),
        meta_description=attr(entry.get("excerpt", parsed["title"])),
        head_extra=head_tags(post_url(entry["date"]), parsed["title"], entry.get("excerpt", parsed["title"]),
                             og_type="article", published=entry["date"], ld=blog_posting_ld(entry, parsed)),
        asset_prefix="../",
        site_name=SITE_NAME,
        site_tagline=SITE_TAGLINE,
        content=content,
    )


PODCAST_SOURCE_PAGE = ROOT / "podcast-source.html"

PODCAST_SOURCE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — podcast source</title>
<meta name="robots" content="noindex">
</head>
<body>
<main>
<p><em>Paste this page's URL into NotebookLM as a source, then generate an Audio Overview. This
page always holds the latest weekday brief — re-add it each morning to get today's content.</em></p>
<h1>{title}</h1>
{window_html}
{top3_html}
{body_html}
{watch_next_html}
</main>
</body>
</html>
"""


def render_podcast_source_page(parsed):
    """A minimal, nav-free rendering of the latest brief at a fixed URL,
    meant to be pasted into NotebookLM as an Audio Overview source — see
    the README's 'Daily podcast' section."""
    window_html = f"<p><em>{escape(parsed['window'])}</em></p>" if parsed["window"] else ""
    top3_html = f"<h2>Top 3</h2>\n{parsed['top3_html']}" if parsed["top3_html"] else ""
    watch_next_html = f"<h2>Watch next</h2>\n{parsed['watch_next_html']}" if parsed["watch_next_html"] else ""
    return PODCAST_SOURCE_TEMPLATE.format(
        title=escape(parsed["title"]),
        window_html=window_html,
        top3_html=top3_html,
        body_html=parsed["body_html"],
        watch_next_html=watch_next_html,
    )


def social_strip():
    """Compact Social Pulse summary for the homepage, read from
    data/social/latest.json when the social listening run has produced one."""
    latest = DATA_DIR / "social" / "latest.json"
    if not latest.exists():
        return ""
    try:
        rep = json.loads(latest.read_text())
    except ValueError:
        return ""
    t = rep.get("totals", {})
    if not t.get("posts"):
        return ""

    def cls(score):
        return "pos" if score >= 15 else ("neg" if score <= -15 else "neu")

    def fmt(score):
        return f"{score:+d}" if score else "0"

    chips = "".join(
        f'<li><span class="brand">{escape(b["name"])}</span>'
        f'<span class="score {cls(b["net_score"])}">{fmt(b["net_score"])}</span>'
        f'<span class="n">{b["posts"]}</span></li>'
        for b in rep.get("brands", [])[:6])
    standouts = [s["name"] for s in rep.get("standouts", {}).get("ships", [])] + \
                [d["name"] for d in rep.get("standouts", {}).get("destinations", [])]
    so = f'<p class="strip-standouts">Standing out: {escape(", ".join(standouts[:4]))}</p>' if standouts else ""
    day = datetime.date.fromisoformat(rep["date"]).strftime("%b %-d")
    return f"""<section class="social-strip">
  <div class="strip-head">
    <p class="strip-title"><a href="social.html">Social Pulse</a> <span class="muted">{day}</span></p>
    <p class="strip-total">{t["posts"]} posts &middot; net <span class="score {cls(t["net_score"])}">{fmt(t["net_score"])}</span></p>
  </div>
  <ul class="strip-brands">{chips}</ul>
  {so}
  <a class="read-more" href="social.html">See brand, ship and destination scores &rarr;</a>
</section>"""


def week_start(d):
    """Monday of the week containing date d."""
    return d - datetime.timedelta(days=d.weekday())


def fmt_range(start, end):
    if start.month == end.month:
        return f"{start.strftime('%b')} {start.day}–{end.day}"
    return f"{start.strftime('%b')} {start.day} – {end.strftime('%b')} {end.day}"


def sidebar_item(e, current=False):
    d = datetime.date.fromisoformat(e["date"])
    cls = ' class="current"' if current else ""
    label = d.strftime("%a %b %-d") + (" · on this page" if current else "")
    return f"""<li{cls}><a href="{e['url']}">
  <span class="side-day">{label}</span>
  <span class="side-excerpt">{escape(html_unescape(e.get('excerpt', '')))}</span>
</a></li>"""


def render_sidebar(entries, latest):
    """Right-hand rail: this week's other briefs listed individually, every
    earlier week collapsed into one expandable group."""
    latest_week = week_start(datetime.date.fromisoformat(latest["date"]))
    this_week = [e for e in entries
                 if week_start(datetime.date.fromisoformat(e["date"])) == latest_week]
    older = [e for e in entries
             if week_start(datetime.date.fromisoformat(e["date"])) < latest_week]

    week_items = "".join(sidebar_item(e, current=(e["date"] == latest["date"])) for e in this_week)
    if len(this_week) == 1:
        week_items += '<li class="side-note">First brief of the week.</li>'

    groups = {}
    for e in older:
        groups.setdefault(week_start(datetime.date.fromisoformat(e["date"])), []).append(e)
    older_html = ""
    for ws in sorted(groups, reverse=True):
        items = groups[ws]
        n = len(items)
        items_html = "".join(sidebar_item(e) for e in items)
        older_html += f"""<details class="side-week">
  <summary><span>Week of {fmt_range(ws, ws + datetime.timedelta(days=4))}</span><span class="side-count">{n} brief{"s" if n != 1 else ""}</span></summary>
  <ul class="side-list">{items_html}</ul>
</details>"""
    older_block = f"""<h2 class="side-heading">Earlier weeks</h2>
{older_html}""" if older_html else ""

    return f"""<aside class="home-sidebar" aria-label="More briefs">
  <section class="side-block">
    <h2 class="side-heading">This week <span class="muted">{fmt_range(latest_week, latest_week + datetime.timedelta(days=4))}</span></h2>
    <ul class="side-list">{week_items}</ul>
  </section>
  <section class="side-block">
    {older_block}
  </section>
  {social_strip()}
</aside>"""


def render_index_page(entries):
    entries = sorted(entries, key=lambda x: x["date"], reverse=True)
    if not entries:
        content = '<p class="empty-state">No posts yet — check back after the next weekday brief.</p>'
        return PAGE_TEMPLATE.format(page_title=SITE_NAME, meta_description=SITE_TAGLINE,
                                    head_extra=head_tags(SITE_URL, SITE_NAME, SITE_TAGLINE, ld=website_ld()),
                                    asset_prefix="", site_name=SITE_NAME,
                                    site_tagline=SITE_TAGLINE, content=content)

    latest = entries[0]
    src = DATA_DIR / f"{latest['date']}.md"
    parsed = parse_source(src.read_text())

    window_html = f'<p class="post-window">{escape(parsed["window"])}</p>' if parsed["window"] else ""
    top3_block = f"""<div class="top-stories" id="top-3">
  <h2>Top 3</h2>
  {parsed['top3_html']}
</div>""" if parsed["top3_html"] else ""
    watch_block = f"""<div class="watch-next" id="watch-next">
  <h2>Watch next</h2>
  {parsed['watch_next_html']}
</div>""" if parsed["watch_next_html"] else ""

    count = len(entries)
    oldest = entries[-1]["display_date"]
    archive_note = f'{count} daily brief{"s" if count != 1 else ""} on file since {oldest}, all searchable.'

    content = f"""<section class="search" id="search">
  <form class="search-form" role="search" onsubmit="return false">
    <label class="search-label" for="search-input">Search every brief</label>
    <div class="search-row">
      <input id="search-input" type="search" placeholder="e.g. Princess, norovirus, RCL guidance, Alaska" autocomplete="off">
      <button type="button" id="search-clear" class="search-clear" hidden>Clear</button>
    </div>
    <p class="search-hint">{archive_note}</p>
    <p id="search-status" class="visually-hidden" role="status" aria-live="polite"></p>
  </form>
  <div id="search-results" class="search-results" hidden></div>
</section>
<div class="home-grid">
  <article class="featured-brief" data-hide-on-search>
    <div class="post-header">
      <p class="post-date"><span class="latest-tag">Latest brief</span> <time datetime="{latest['date']}">{latest['display_date']}</time></p>
      <h1><a href="{latest['url']}">{escape(parsed['title'])}</a></h1>
      {window_html}
    </div>
    {podcast_player(latest['date'])}
    {top3_block}
    <div class="post-body">
    {parsed['body_html']}
    </div>
    {watch_block}
    <p class="permalink"><a href="{latest['url']}">Permanent link to this brief &rarr;</a></p>
  </article>
  {render_sidebar(entries, latest)}
</div>
<script src="assets/search.js" defer></script>"""

    page = PAGE_TEMPLATE.format(
        page_title=SITE_NAME,
        meta_description=SITE_TAGLINE,
        head_extra=head_tags(SITE_URL, SITE_NAME, SITE_TAGLINE, ld=website_ld()),
        asset_prefix="",
        site_name=SITE_NAME,
        site_tagline=SITE_TAGLINE,
        content=content,
    )
    return page.replace('<main id="main">', '<main id="main" class="home">', 1)


NOT_FOUND_PAGE = ROOT / "404.html"


def render_404_page():
    """Branded 404 for the GitHub Pages project site. It can be served at any
    path, so every link and asset uses the absolute SITE_URL."""
    content = f"""<article>
  <div class="post-header">
    <h1>Page not found</h1>
    <p class="post-window">That page isn't here. It may have moved, or the link may be mistyped.</p>
  </div>
  <div class="post-body">
    <p><a href="{SITE_URL}">Read the latest brief</a>, <a href="{SITE_URL}index.html#search">search every brief</a>, or see the <a href="{SITE_URL}social.html">Social Pulse</a>.</p>
  </div>
</article>"""
    return PAGE_TEMPLATE.format(
        page_title=escape(f"Page not found | {SITE_NAME}"),
        meta_description=attr(SITE_TAGLINE),
        head_extra=head_tags(None, f"Page not found, {SITE_NAME}", SITE_TAGLINE, robots="noindex"),
        asset_prefix=SITE_URL,
        site_name=SITE_NAME,
        site_tagline=SITE_TAGLINE,
        content=content,
    )


def write_feed(entries):
    """Atom feed of the latest FEED_SIZE briefs at the site root (feed.xml)."""
    entries = sorted(entries, key=lambda x: x["date"], reverse=True)[:FEED_SIZE]
    updated = f"{entries[0]['date']}T00:00:00Z" if entries else "1970-01-01T00:00:00Z"
    items = []
    for e in entries:
        url = post_url(e["date"])
        items.append(f"""  <entry>
    <title>{escape(no_em(e['title']))}</title>
    <link rel="alternate" type="text/html" href="{escape(url)}"/>
    <id>{escape(url)}</id>
    <published>{e['date']}T00:00:00Z</published>
    <updated>{e['date']}T00:00:00Z</updated>
    <summary>{escape(no_em(html_unescape(e.get('excerpt', ''))))}</summary>
  </entry>""")
    feed = f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en">
  <title>{escape(SITE_NAME)}</title>
  <subtitle>{escape(SITE_TAGLINE)}</subtitle>
  <link rel="alternate" type="text/html" href="{SITE_URL}"/>
  <link rel="self" type="application/atom+xml" href="{SITE_URL}feed.xml"/>
  <id>{SITE_URL}feed.xml</id>
  <updated>{updated}</updated>
  <author><name>{escape(SITE_NAME)}</name><uri>{SITE_URL}</uri></author>
{chr(10).join(items)}
</feed>
"""
    FEED_FILE.write_text(feed)
    return len(items)


def write_sitemap():
    """sitemap.xml at the site root, rebuilt from the pages on disk: the
    homepage, every post, social.html and every social day page. A github.io
    project site cannot serve robots.txt, so submit this URL in Search Console
    (https://spencertownley-sys.github.io/CruiseNewsYouCanUse/sitemap.xml)."""
    date_re = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    posts = sorted(p.stem for p in POSTS_DIR.glob("*.html") if date_re.match(p.stem))
    social = sorted(p.stem for p in (ROOT / "social").glob("*.html") if date_re.match(p.stem))
    urls = []
    if posts:
        urls.append((SITE_URL, posts[-1]))
    if (ROOT / "social.html").exists() and social:
        urls.append((SITE_URL + "social.html", social[-1]))
    urls += [(post_url(d), d) for d in reversed(posts)]
    urls += [(f"{SITE_URL}social/{d}.html", d) for d in reversed(social)]
    body = "\n".join(f"  <url><loc>{escape(u)}</loc><lastmod>{d}</lastmod></url>" for u, d in urls)
    SITEMAP_FILE.write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                            f"{body}\n</urlset>\n")
    return len(urls)


def rebuild_pages():
    """Re-render every post page and index.html from data/ after a template
    change. Reads data/ but never writes it (the daily job owns those files)."""
    entries = load_manifest()
    POSTS_DIR.mkdir(exist_ok=True)
    n = 0
    for e in entries:
        src = DATA_DIR / f"{e['date']}.md"
        if not src.exists():
            continue
        (POSTS_DIR / f"{e['date']}.html").write_text(render_post_page(e, parse_source(src.read_text())))
        n += 1
    (ROOT / "index.html").write_text(render_index_page(entries))
    # podcast-source.html always holds the newest brief, so re-render it from that one.
    newest = max((e for e in entries if (DATA_DIR / f"{e['date']}.md").exists()), key=lambda e: e["date"], default=None)
    if newest:
        PODCAST_SOURCE_PAGE.write_text(render_podcast_source_page(parse_source((DATA_DIR / f"{newest['date']}.md").read_text())))
    NOT_FOUND_PAGE.write_text(render_404_page())
    n_feed = write_feed(entries)
    n_urls = write_sitemap()
    print(f"Re-rendered {n} post page(s), index.html, podcast-source.html, feed.xml ({n_feed}) and sitemap.xml ({n_urls}); data/ untouched")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", help="Path to the source Markdown file for this post")
    ap.add_argument("--date", help="ISO date (YYYY-MM-DD) for this post; inferred from title if omitted")
    ap.add_argument("--rebuild", action="store_true",
                    help="Re-render all existing pages from data/ without changing data/ (after a template change)")
    args = ap.parse_args()
    if args.rebuild:
        rebuild_pages()
        return
    if not args.md:
        ap.error("--md is required (or use --rebuild)")

    src_path = Path(args.md)
    md_text = src_path.read_text()
    parsed = parse_source(md_text)

    if args.date:
        post_date = datetime.date.fromisoformat(args.date)
    else:
        post_date = extract_date_from_title(parsed["title"], datetime.date.today())

    date_iso = post_date.isoformat()
    display_date = post_date.strftime("%A, %B %-d, %Y")
    slug = date_iso
    url = f"posts/{slug}.html"

    # Build a short excerpt from the first Top 3 item, stripped of markdown/html.
    excerpt_source = parsed["top3_html"] or parsed["body_html"]
    excerpt_text = re.sub(r"<[^>]+>", " ", excerpt_source)
    excerpt_text = html_unescape(re.sub(r"\s+", " ", excerpt_text).strip())
    excerpt = (excerpt_text[:180] + "…") if len(excerpt_text) > 180 else excerpt_text

    entries = load_manifest()
    entries = [e for e in entries if e["date"] != date_iso]  # replace if re-publishing same date
    entry = {
        "date": date_iso,
        "display_date": display_date,
        "title": parsed["title"],
        "window": parsed["window"],
        "excerpt": excerpt,
        "url": url,
    }
    entries.append(entry)
    save_manifest(entries)

    POSTS_DIR.mkdir(exist_ok=True)
    post_html = render_post_page(entry, parsed)
    (POSTS_DIR / f"{slug}.html").write_text(post_html)

    index_html = render_index_page(entries)
    (ROOT / "index.html").write_text(index_html)

    PODCAST_SOURCE_PAGE.write_text(render_podcast_source_page(parsed))

    n_records = rebuild_search_index(entries)
    NOT_FOUND_PAGE.write_text(render_404_page())
    n_feed = write_feed(entries)
    n_urls = write_sitemap()

    print(f"Wrote posts/{slug}.html")
    print(f"Updated index.html ({len(entries)} post(s) total)")
    print(f"Updated data/posts.json")
    print(f"Updated podcast-source.html (paste its URL into NotebookLM for today's Audio Overview)")
    print(f"Rebuilt data/search.json ({n_records} searchable sections)")
    print(f"Updated feed.xml ({n_feed} entries) and sitemap.xml ({n_urls} URLs)")


if __name__ == "__main__":
    main()
