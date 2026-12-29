#!/usr/bin/env python3
"""
Turn a day's two-host podcast script into an MP3 episode with free, local voices.

Usage:
    python3 scripts/make_podcast.py --date 2026-12-29

Reads   data/podcast/<date>.txt   one line per turn, "A: ..." or "B: ..."
          A = Ava  (Kokoro voice af_heart)
          B = Mike (Kokoro voice am_michael)
Writes  podcast/<date>.mp3        48 kbps mono MP3 with a short chime at each end
        podcast.xml               RSS podcast feed of the newest episodes
        podcast.html              episode list with players

Voices come from Kokoro-82M (Apache 2.0) run locally through kokoro-onnx, so
there is no account, key or per-use cost. The model files (~350 MB) are
downloaded once to ~/.cache/kokoro-onnx and never committed.

Needs: pip install kokoro-onnx soundfile --break-system-packages, and ffmpeg.
Older MP3s beyond KEEP_EPISODES are deleted to keep the Pages site small;
their scripts stay in data/podcast/.
After this, re-run publish_post.py for the date so the post page and homepage
pick up the player.
"""

import argparse
import datetime
import email.utils
import subprocess
import sys
import tempfile
import urllib.request
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "data" / "podcast"
EPISODES_DIR = ROOT / "podcast"
FEED = ROOT / "podcast.xml"
PAGE = ROOT / "podcast.html"
SITE_URL = "https://spencertownley-sys.github.io/CruiseNewsYouCanUse/"
SHOW = "Cruise News You Can Use"
KEEP_EPISODES = 60

CACHE = Path.home() / ".cache" / "kokoro-onnx"
MODEL_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
VOICES = {"A": "af_heart", "B": "am_michael"}
SPEED = 1.05
GAP_SECONDS = 0.35


def ensure_models():
    CACHE.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        dest = CACHE / name
        if not dest.exists() or dest.stat().st_size < 1_000_000:
            print(f"Downloading {name} (one time)...")
            tmp = dest.with_suffix(".part")
            urllib.request.urlretrieve(MODEL_BASE + name, tmp)
            tmp.rename(dest)
    return CACHE / MODEL_FILES[0], CACHE / MODEL_FILES[1]


def read_turns(path):
    turns = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        who, sep, text = line.partition(":")
        if not sep or who.strip() not in VOICES or not text.strip():
            sys.exit(f"{path}:{n}: each line must start with 'A:' or 'B:'")
        turns.append((who.strip(), text.strip()))
    if not turns:
        sys.exit(f"{path} has no lines")
    return turns


def render_voice(turns, wav_out):
    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro

    model, voices = ensure_models()
    tts = Kokoro(str(model), str(voices))
    parts, sr = [], 24000
    for who, text in turns:
        audio, sr = tts.create(text, voice=VOICES[who], speed=SPEED, lang="en-us")
        parts += [audio, np.zeros(int(sr * GAP_SECONDS), dtype=audio.dtype)]
    sf.write(wav_out, np.concatenate(parts), sr)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


def make_chime(out):
    ffmpeg("-f", "lavfi", "-i", "sine=f=523.25:d=0.9", "-f", "lavfi", "-i", "sine=f=659.25:d=0.9",
           "-f", "lavfi", "-i", "sine=f=783.99:d=1.6", "-filter_complex",
           "[0]afade=t=out:st=0.5:d=0.4,volume=0.25[a];"
           "[1]adelay=250|250,afade=t=out:st=0.75:d=0.4,volume=0.22[b];"
           "[2]adelay=500|500,afade=t=out:st=1.4:d=0.7,volume=0.2[c];"
           "[a][b][c]amix=inputs=3:normalize=0,apad=pad_dur=0.4,aresample=24000[o]",
           "-map", "[o]", "-ac", "1", str(out))


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def episode_title(d):
    return f"{SHOW} — {d.strftime('%a %b')} {d.day}, {d.year}"


def episodes():
    eps = []
    for mp3 in sorted(EPISODES_DIR.glob("*.mp3"), reverse=True):
        try:
            d = datetime.date.fromisoformat(mp3.stem)
        except ValueError:
            continue
        script = SCRIPTS_DIR / f"{mp3.stem}.txt"
        summary = ""
        if script.exists():
            first = [t for _, t in read_turns(script)]
            summary = " ".join(first[1:3])[:400]
        eps.append({"date": d, "file": mp3, "size": mp3.stat().st_size, "secs": duration(mp3), "summary": summary})
    return eps


def fmt_secs(s):
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


def write_feed(eps):
    items = []
    for e in eps:
        url = f"{SITE_URL}podcast/{e['file'].name}"
        pub = email.utils.format_datetime(datetime.datetime.combine(e["date"], datetime.time(15, 0), datetime.timezone.utc))
        items.append(f"""  <item>
    <title>{escape(episode_title(e['date']))}</title>
    <description>{escape(e['summary'])}</description>
    <link>{SITE_URL}posts/{e['date'].isoformat()}.html</link>
    <guid isPermaLink="false">cnycu-{e['date'].isoformat()}</guid>
    <pubDate>{pub}</pubDate>
    <enclosure url="{url}" length="{e['size']}" type="audio/mpeg"/>
    <itunes:duration>{fmt_secs(e['secs'])}</itunes:duration>
  </item>""")
    FEED.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
  <title>{escape(SHOW)}</title>
  <link>{SITE_URL}</link>
  <atom:link href="{SITE_URL}podcast.xml" rel="self" type="application/rss+xml"/>
  <description>A five-minute weekday rundown of cruise industry news, made from each day's brief.</description>
  <language>en-us</language>
  <itunes:author>{escape(SHOW)}</itunes:author>
  <itunes:explicit>false</itunes:explicit>
  <itunes:category text="News"/>
{chr(10).join(items)}
</channel>
</rss>
""")


def write_page(eps):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import publish_post as pp

    rows = "\n".join(
        f"""<li class="episode">
  <h2><a href="posts/{e['date'].isoformat()}.html">{escape(episode_title(e['date']))}</a></h2>
  <p class="episode-meta">{fmt_secs(e['secs'])} &middot; <a href="podcast/{e['file'].name}" download>Download MP3</a></p>
  <audio controls preload="none" src="podcast/{e['file'].name}"></audio>
</li>""" for e in eps) or '<li class="episode">No episodes yet.</li>'
    content = f"""<a class="back-link" href="index.html">&larr; All posts</a>
<article>
  <div class="post-header">
    <h1>The podcast</h1>
    <p class="post-window">A five-minute, two-host rundown of each weekday brief.</p>
  </div>
  <p>To get new episodes automatically, add this feed to any podcast app that accepts a feed URL
  (Apple Podcasts: Library, then Follow a Show by URL; Pocket Casts or Overcast: Add by URL):<br>
  <code>{SITE_URL}podcast.xml</code></p>
  <ol class="episodes">
{rows}
  </ol>
</article>"""
    desc = "A five-minute weekday podcast of cruise industry news."
    head = pp.head_tags(SITE_URL + "podcast.html", f"Podcast — {SHOW}", desc)
    head += f'<link rel="alternate" type="application/rss+xml" title="{escape(SHOW)} podcast" href="{SITE_URL}podcast.xml">\n'
    PAGE.write_text(pp.PAGE_TEMPLATE.format(
        page_title=escape(f"Podcast — {SHOW}"), meta_description=desc, head_extra=head,
        asset_prefix="", site_name=pp.SITE_NAME, site_tagline=pp.SITE_TAGLINE, content=content))


def prune():
    mp3s = sorted(EPISODES_DIR.glob("*.mp3"), reverse=True)
    for old in mp3s[KEEP_EPISODES:]:
        old.unlink()
        print(f"Removed old episode {old.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="YYYY-MM-DD")
    ap.add_argument("--feed-only", action="store_true", help="Rebuild podcast.xml and podcast.html only")
    args = ap.parse_args()
    d = datetime.date.fromisoformat(args.date)
    EPISODES_DIR.mkdir(exist_ok=True)
    if not args.feed_only:
        turns = read_turns(SCRIPTS_DIR / f"{d.isoformat()}.txt")
        out = EPISODES_DIR / f"{d.isoformat()}.mp3"
        with tempfile.TemporaryDirectory() as tmp:
            voice, chime = Path(tmp) / "voice.wav", Path(tmp) / "chime.wav"
            render_voice(turns, voice)
            make_chime(chime)
            ffmpeg("-i", str(chime), "-i", str(voice), "-i", str(chime), "-filter_complex",
                   "[0][1][2]concat=n=3:v=0:a=1,loudnorm=I=-16:TP=-1.5:LRA=11[o]", "-map", "[o]",
                   "-ar", "44100", "-ac", "1", "-b:a", "48k", "-id3v2_version", "3",
                   "-metadata", f"title={episode_title(d)}", "-metadata", f"artist={SHOW}", str(out))
        print(f"Wrote {out.relative_to(ROOT)} ({fmt_secs(duration(out))}, {out.stat().st_size // 1024} KB)")
        prune()
    eps = episodes()
    write_feed(eps)
    write_page(eps)
    print(f"Updated podcast.xml and podcast.html ({len(eps)} episode(s))")


if __name__ == "__main__":
    main()
