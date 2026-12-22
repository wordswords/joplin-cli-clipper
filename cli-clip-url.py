#!/usr/bin/env python3
"""cli-clip-url: fetch a URL, convert to Markdown, import into a Joplin notebook via joplin-cli."""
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
JUNK = ["script", "style", "noscript", "iframe", "svg", "form", "nav", "header",
        "footer", "aside", "button", "template"]
JUNK_RE = re.compile(r"cookie|consent|banner|popup|modal|newsletter|breadcrumb", re.I)
MIN_CHARS = 300


class Joplin:
    def __init__(self, profile=None):
        self.base = ["joplin"] + (["--profile", str(Path(profile).expanduser())] if profile else [])

    def run(self, *args, check=True):
        cmd = self.base + list(args)
        p = subprocess.run(cmd, capture_output=True, text=True)
        if check and p.returncode != 0:
            sys.exit(f"error: {' '.join(cmd)}\n{p.stdout}{p.stderr}")
        return p

    def ensure_notebook(self, name, create=True):
        p = self.run("ls", "/", "-f", "json", check=False)
        titles = set()
        if p.returncode == 0:
            try:
                titles = {f.get("title") for f in json.loads(p.stdout)}
            except json.JSONDecodeError:
                titles = {l.strip() for l in p.stdout.splitlines()}
        if name in titles:
            return
        if not create:
            sys.exit(f"error: notebook '{name}' not found")
        self.run("mkbook", name)
        print(f"created notebook: {name}")


def fetch(url, timeout):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    return r


def text_len(soup):
    return len(re.sub(r"\s+", " ", soup.get_text(" ", strip=True)))


def clean(soup):
    for t in soup(JUNK):
        t.decompose()
    for t in soup.find_all(True):
        if t.attrs is None:
            continue
        ident = " ".join([t.get("id", "") or "", " ".join(t.get("class", []) or [])])
        if ident.strip() and JUNK_RE.search(ident):
            t.decompose()
    return soup


def full_page_soup(html):
    soup = BeautifulSoup(html, "lxml")
    full_len = text_len(soup)
    clean(soup)
    root = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"})
    if root is None or text_len(root) < max(MIN_CHARS, 0.3 * full_len):
        root = soup.body or soup
    return BeautifulSoup(str(root), "lxml")


def pick_content(html, force_full, debug):
    page_len = text_len(BeautifulSoup(html, "lxml"))
    if not force_full:
        doc = Document(html)
        soup = BeautifulSoup(doc.summary(html_partial=True), "lxml")
        n = text_len(soup)
        if debug:
            print(f"debug: readability={n} chars, page={page_len} chars", file=sys.stderr)
        if n >= MIN_CHARS and n >= 0.15 * page_len:
            return doc.short_title(), soup, "readability"
        print("note: Readability output too small, using full-page extraction", file=sys.stderr)
    soup = full_page_soup(html)
    title = BeautifulSoup(html, "lxml").title
    return (title.get_text() if title else ""), soup, "full-page"


def download_images(soup, base_url, outdir, timeout):
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-original") or ""
        if not src or src.startswith("data:"):
            img.decompose()
            continue
        full = urljoin(base_url, src)
        try:
            r = requests.get(full, headers={"User-Agent": UA, "Referer": base_url}, timeout=timeout)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"warn: image skipped {full}: {e}", file=sys.stderr)
            img.decompose()
            continue
        ext = Path(urlparse(full).path).suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}:
            ext = mimetypes.guess_extension(r.headers.get("content-type", "").split(";")[0]) or ".jpg"
        name = hashlib.sha1(full.encode()).hexdigest()[:12] + ext
        (outdir / name).write_bytes(r.content)
        img["src"] = name
        for a in ("srcset", "data-src", "data-original", "sizes"):
            img.attrs.pop(a, None)


def to_markdown(url, html, outdir, timeout, force_full, debug):
    title, soup, mode = pick_content(html, force_full, debug)
    title = re.sub(r"\s+", " ", (title or "")).strip() or urlparse(url).netloc
    for a in soup.find_all("a", href=True):
        a["href"] = urljoin(url, a["href"])
    download_images(soup, url, outdir, timeout)
    md = markdownify(str(soup), heading_style="ATX", bullets="-")
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return title, md, mode


def main():
    ap = argparse.ArgumentParser(description="Clip a URL into a Joplin notebook as Markdown.")
    ap.add_argument("url")
    ap.add_argument("notebook")
    ap.add_argument("--profile")
    ap.add_argument("--full-page", action="store_true", help="skip Readability, keep whole page body")
    ap.add_argument("--no-create", action="store_true")
    ap.add_argument("--sync", action="store_true")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--debug", action="store_true", help="verbose; keep temp dir")
    a = ap.parse_args()

    if not shutil.which("joplin"):
        sys.exit("error: 'joplin' not found in PATH")
    if not re.match(r"^https?://", a.url):
        a.url = "https://" + a.url

    jop = Joplin(a.profile)
    tmp = Path(tempfile.mkdtemp(prefix="joplin-clip-"))
    try:
        r = fetch(a.url, a.timeout)
        title, md, mode = to_markdown(r.url, r.text, tmp, a.timeout, a.full_page, a.debug)
        if len(md) < 100:
            sys.exit(f"error: extracted only {len(md)} chars of Markdown from {r.url}; "
                     "page is probably rendered by JavaScript. Nothing imported.")
        clipped = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        safe = re.sub(r'[\\/:*?"<>|]', "-", title)[:120].strip() or "clip"
        doc = f"# {title}\n\n> Source: <{r.url}>  \n> Clipped: {clipped}\n\n---\n\n{md}\n"
        mdfile = tmp / f"{safe}.md"
        mdfile.write_text(doc, encoding="utf-8")

        jop.ensure_notebook(a.notebook, not a.no_create)
        jop.run("import", "--format", "md", "--force", str(mdfile), a.notebook)
        print(f"imported '{title}' -> '{a.notebook}' [{mode}, {len(md)} chars of body]")
        if a.sync:
            jop.run("sync")
    finally:
        if a.debug:
            print(f"temp dir kept: {tmp}", file=sys.stderr)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
