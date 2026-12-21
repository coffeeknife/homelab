#!/usr/bin/env python3
"""comictagger-run: tag Kapowarr's comic imports with ComicInfo.xml from ComicVine.

Runs as a CronJob in the comictagger image. For every file Kapowarr links to a
ComicVine issue it makes sure ComicInfo.xml carries that issue's metadata, the
correct Series and Volume = the volume's start year, so Kavita (Comic/ComicVine
library type: series = "Series (Volume)") never splits a series.

* Exact matching: uses the ComicVine issue id Kapowarr already has (--id), never
  a fuzzy search.
* Idempotent: a file is skipped when its <Web> already points at that issue id
  and <Volume> is the start year.
* Safe: every file is copied to BACKUP_DIR (same relative path) before its first
  rewrite, and after tagging every non-ComicInfo member is compared (name, size,
  CRC) with the backup; any difference restores the backup.
* Files Kapowarr links to several issues (ranges) only get Series/Volume set
  offline, so they aren't mislabelled as a single issue.
* Only Kapowarr-managed files are touched; at most MAX_PER_RUN per run
  (ComicVine rate limits; -w waits when limited).
"""
import json, os, re, shutil, subprocess, sys, urllib.request, zipfile

KAPOWARR = os.environ.get("KAPOWARR_URL", "http://kapowarr.arr-stack.svc.cluster.local:5656")
CV_KEY = os.environ["CV_API_KEY"]
ROOT = os.environ.get("COMICS_ROOT", "/data/comics")
BACKUP_DIR = os.environ.get("BACKUP_DIR", "/data/downloads/comictagger-backup")
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "40"))
ONLY_MATCH = os.environ.get("ONLY_MATCH", "")          # regex on file path, for testing
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"


def log(msg):
    print(f"[comictagger] {msg}", flush=True)


def kap(method, path, body=None, key=None):
    url = KAPOWARR + "/api" + path + (f"?api_key={key}" if key else "")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["result"]


def comicinfo(path):
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith("comicinfo.xml")]
            return z.read(names[0]).decode("utf-8", "replace") if names else ""
    except zipfile.BadZipFile:
        return None


def tag(x, t):
    m = re.search(r"<%s>([^<]*)</%s>" % (t, t), x or "")
    return m.group(1).strip() if m else None


def members(path):
    with zipfile.ZipFile(path) as z:
        return {(i.filename, i.file_size, i.CRC) for i in z.infolist()
                if not i.filename.lower().endswith("comicinfo.xml")}


def ct(args):
    cmd = ["comictagger", "-s", "-t", "CR", "--cv-api-key", CV_KEY] + args
    if DRY_RUN:
        cmd.append("-n")
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    out = "\n".join(l for l in (p.stdout + p.stderr).splitlines()
                    if "unrar-cffi" not in l and "PyQt5" not in l and CV_KEY not in l)
    return p.returncode, out


def main():
    key = kap("POST", "/auth", {})["api_key"]
    work = []  # (path, [cv issue ids], series, year)
    for v in kap("GET", "/volumes", key=key):
        d = kap("GET", f"/volumes/{v['id']}", key=key)
        year = d.get("year")
        byfile = {}
        for i in d.get("issues", []):
            for f in i.get("files", []):
                byfile.setdefault(f["filepath"], []).append(i.get("comicvine_id"))
        for path, ids in byfile.items():
            if path.startswith(ROOT + "/") and path.lower().endswith(".cbz") and (not ONLY_MATCH or re.search(ONLY_MATCH, path)):
                work.append((path, [x for x in ids if x], d["title"], year))
    log(f"{len(work)} Kapowarr-managed .cbz files{' matching ' + ONLY_MATCH if ONLY_MATCH else ''}; max {MAX_PER_RUN} per run{' (DRY_RUN)' if DRY_RUN else ''}")

    done = skipped = failed = 0
    for path, ids, series, year in work:
        if done >= MAX_PER_RUN:
            log(f"per-run cap reached; remaining files wait for the next run")
            break
        # Kapowarr can rename/delete files between our volume listing and here
        # (e.g. a volume deleted in its UI mid-run); skip, don't abort.
        if not os.path.isfile(path):
            log(f"SKIP (file no longer exists): {path}"); continue
        try:
            x = comicinfo(path)
        except OSError as e:
            log(f"SKIP (unreadable: {e}): {path}"); failed += 1; continue
        if x is None:
            log(f"SKIP (not a valid zip): {path}"); failed += 1; continue
        single = len(ids) == 1
        if single and re.search(rf"4000-{ids[0]}/", tag(x, "Web") or "") and tag(x, "Volume") == str(year):
            skipped += 1; continue
        if not single and tag(x, "Series") == series and tag(x, "Volume") == str(year):
            skipped += 1; continue

        rel = os.path.relpath(path, ROOT)
        bk = os.path.join(BACKUP_DIR, rel)
        try:
            if not DRY_RUN and not os.path.exists(bk):
                os.makedirs(os.path.dirname(bk), exist_ok=True)
                shutil.copy2(path, bk)
            before = members(path)
        except OSError as e:
            log(f"SKIP (could not back up/read: {e}): {rel}"); failed += 1; continue

        if single:
            rc, out = ct(["-o", "--id", str(ids[0]), "--overwrite", "-w", path])
            if rc == 0:
                rc, out2 = ct(["-m", f"volume={year}", path]); out += "\n" + out2
            how = f"ComicVine issue {ids[0]}"
        else:
            safe = series.replace(",", "^,")
            rc, out = ct(["-m", f"series={safe}, volume={year}", path])
            how = f"series/volume only (file covers {len(ids)} issues)"

        if DRY_RUN:
            log(f"DRY_RUN would tag {rel} via {how}"); done += 1; continue
        if rc != 0 or members(path) != before:
            log(f"FAILED {rel} (rc={rc}); restoring backup. Output: {out[-400:]}")
            shutil.copy2(bk, path); failed += 1; continue
        x2 = comicinfo(path)
        log(f"tagged {rel} via {how}: Series={tag(x2,'Series')!r} Volume={tag(x2,'Volume')!r} Number={tag(x2,'Number')!r}")
        done += 1
    log(f"done: {done} tagged, {skipped} already correct, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
