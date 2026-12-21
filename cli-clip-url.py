#!/usr/bin/env python3
"""joplin-clip: fetch a URL, convert to Markdown, import into a Joplin notebook via joplin-cli."""
import argparse, hashlib, json, mimetypes, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify
from readability import Document

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        sys.exit(f"error: {' '.join(cmd)}\n{p.stdout}{p.stderr}")
    return p


def fetch(url, timeout):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    return r


def download_images(soup, base_url, outdir, timeout):
    n = 0
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or img.get("data-original") or "")
        if not src or src.startswith("data:"):
            img.decompose() if not src else None
            continue
        full = urljoin(base_url, src)
        try:
            r = requests.get(full, headers={"User-Agent": UA, "Referer": base_url}, timeout=timeout)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"warn: image skipped {full}: {e}", file=sys.stderr)
            continue
        ext = Path(urlparse(full).path).suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}:
            ext = mimetypes.guess_extension(r.headers.get("content-type", "").split(";")[0]) or ".jpg"
        name = hashlib.sha1(full.encode()).hexdigest()[:12] + ext
        (outdir / name).write_bytes(r.content)
        img["src"] = name
        for a in ("srcset", "data-src", "data-original", "sizes"):
            img.attrs.pop(a, None)
        n += 1
    return n


def absolutize_links(soup, base_url):
    for a in soup.find_all("a", href=True):
        a["href"] = urljoin(base_url, a["href"])


def to_markdown(url, html, outdir, timeout, full_page):
    if full_page:
        soup_full = BeautifulSoup(html, "lxml")
        title = (soup_full.title.string or "").strip() if soup_full.title else ""
        for t in soup_full(["script", "style", "noscript", "iframe"]):
            t.decompose()
        body = soup_full.body or soup_full
        soup = BeautifulSoup(str(body), "lxml")
    else:
        doc = Document(html)
        title = (doc.short_title() or "").strip()
        soup = BeautifulSoup(doc.summary(html_partial=True), "lxml")
    title = re.sub(r"\s+", " ", title) or urlparse(url).netloc
    absolutize_links(soup, url)
    download_images(soup, url, outdir, timeout)
    md = markdownify(str(soup), heading_style="ATX", bullets="-", code_language="")
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return title, md


def ensure_notebook(name, create):
    p = run(["joplin", "ls", "/", "-f", "json"], check=False)
    existing = set()
    if p.returncode == 0:
        try:
            existing = {f.get("title") for f in json.loads(p.stdout)}
        except json.JSONDecodeError:
            existing = {l.strip() for l in p.stdout.splitlines()}
    if name in existing:
        return
    if not create:
        sys.exit(f"error: notebook '{name}' not found (omit --no-create to auto-create)")
    run(["joplin", "mkbook", name])
    print(f"created notebook: {name}")


def main():
    ap = argparse.ArgumentParser(description="Clip a URL into a Joplin notebook as Markdown.")
    ap.add_argument("url")
    ap.add_argument("notebook", help="target notebook title")
    ap.add_argument("--profile", help="Joplin profile dir (e.g. ~/.config/joplin)")
    ap.add_argument("--full-page", action="store_true", help="keep whole page, not just the article")
    ap.add_argument("--no-create", action="store_true", help="fail if notebook doesn't exist")
    ap.add_argument("--sync", action="store_true", help="run 'joplin sync' afterwards")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--keep", action="store_true", help="keep temp dir for debugging")
    a = ap.parse_args()

    if not shutil.which("joplin"):
        sys.exit("error: 'joplin' not found in PATH (npm install -g joplin)")
    if not re.match(r"^https?://", a.url):
        a.url = "https://" + a.url

    base = ["joplin"] + (["--profile", str(Path(a.profile).expanduser())] if a.profile else [])
    tmp = Path(tempfile.mkdtemp(prefix="joplin-clip-"))
    try:
        r = fetch(a.url, a.timeout)
        title, md = to_markdown(r.url, r.text, tmp, a.timeout, a.full_page)
        clipped = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        safe = re.sub(r'[\\/:*?"<>|]', "-", title)[:120].strip() or "clip"
        doc = f"# {title}\n\n> Source: <{r.url}>  \n> Clipped: {clipped}\n\n---\n\n{md}\n"
        mdfile = tmp / f"{safe}.md"
        mdfile.write_text(doc, encoding="utf-8")

        ensure_notebook_cmd = base
        # ensure_notebook uses plain 'joplin'; swap in profile-aware prefix
        global run
        _orig = run
        run = lambda cmd, check=True: _orig(base + cmd[1:], check)
        ensure_notebook(a.notebook, not a.no_create)
        run(["joplin", "import", "--format", "md", "--force", str(mdfile), a.notebook])
        print(f"imported '{title}' -> '{a.notebook}' ({len(doc)} chars)")
        if a.sync:
            run(["joplin", "sync"])
    finally:
        if a.keep:
            print(f"temp kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
