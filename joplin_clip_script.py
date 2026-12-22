#!/usr/bin/env python3
"""joplin_clip_script.py - build a bash script of cli-clip-url.py calls from rows that have a joplin_notebook.

For every row with a non-empty joplin_notebook, appends:
    ./cli-clip-url.py '<url>' '<joplin_notebook>'

Usage:
    python joplin_clip_script.py spreadsheet.csv                # -> spreadsheet_clip.sh
    python joplin_clip_script.py sheet.xlsx -o clip.sh --keep-duplicates
"""
import argparse, csv, os, re, stat, sys

def sq(s):
    """Always single-quote for bash; embedded ' becomes '\\''."""
    return "'" + s.replace("'", "'\\''") + "'"

def read_rows(path):
    if path.lower().endswith((".xlsx", ".xlsm")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            sys.exit("Reading .xlsx needs openpyxl (pip install openpyxl), or export the sheet as CSV.")
        ws = load_workbook(path, read_only=True, data_only=True).active
        it = ws.iter_rows(values_only=True)
        header = [str(h).strip() if h is not None else "" for h in next(it)]
        for r in it:
            yield {h: ("" if v is None else str(v)) for h, v in zip(header, r)}
    else:
        with open(path, newline="", encoding="utf-8-sig") as f:
            yield from csv.DictReader(f)

def clean(s):
    return re.sub(r"[\r\n]+", " ", (s or "")).strip()

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spreadsheet")
    ap.add_argument("-o", "--output")
    ap.add_argument("--script", default="./cli-clip-url.py", help="command to call (default ./cli-clip-url.py)")
    ap.add_argument("--url-col", default="url")
    ap.add_argument("--notebook-col", default="joplin_notebook")
    ap.add_argument("--keep-duplicates", action="store_true", help="keep repeated url+notebook pairs")
    a = ap.parse_args(argv)

    out = a.output or os.path.splitext(a.spreadsheet)[0] + "_clip.sh"
    lines, seen = [], set()
    total = skipped_nourl = dupes = 0
    for row in read_rows(a.spreadsheet):
        nb = clean(row.get(a.notebook_col))
        if not nb:
            continue
        total += 1
        url = clean(row.get(a.url_col))
        if not url:
            skipped_nourl += 1
            continue
        key = (url, nb)
        if key in seen and not a.keep_duplicates:
            dupes += 1
            continue
        seen.add(key)
        lines.append(f"{a.script} {sq(url)} {sq(nb)}")

    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("#!/usr/bin/env bash\n")
        f.write("\n".join(lines) + ("\n" if lines else ""))
    os.chmod(out, os.stat(out).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"{total} rows with a notebook; wrote {len(lines)} commands to {out} "
          f"({skipped_nourl} skipped: no URL, {dupes} duplicates dropped)")

if __name__ == "__main__":
    main()
