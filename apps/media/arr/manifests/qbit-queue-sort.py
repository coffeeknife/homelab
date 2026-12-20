#!/usr/bin/env python3
"""qbit-queue-sort: order qBittorrent's download queue by seeders, descending.

Runs as a CronJob. Reads the torrent list, takes the torrents that are still
downloading and have a queue position (priority > 0), sorts them by seeders
(swarm seed count from the tracker, falling back to connected seeds) highest
first, and moves them into that order with the queue-priority endpoints.

It ONLY changes queue positions: it never starts, stops, pauses, deletes,
re-tags or edits settings. If the queue is already in order it sends nothing.
Seeders are compared in doubling buckets (0, 1, 2-3, 4-7, ... 128-255, ...):
seed counts wobble every few minutes, and a strict sort would keep swapping
which torrents hold the active download slots (and so start/queue them back
and forth). Within a bucket, and for ties such as never-started torrents with
no tracker data yet (reported as 0), the current relative order is kept.
"""
import http.cookiejar
import json
import os
import sys
import urllib.parse
import urllib.request

QBIT_URL = os.environ.get("QBIT_URL", "http://qbittorrent-vpn.arr-stack.svc.cluster.local:8080")
USER = os.environ["QBITTORRENT_USER"]
PASSWORD = os.environ["QBITTORRENT_PASS"]
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"

_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(path, data=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(QBIT_URL + path, data=body, headers={"Referer": QBIT_URL})
    with _opener.open(req, timeout=30) as resp:
        return resp.read().decode()


def seeders(t):
    return max(t.get("num_complete") or 0, t.get("num_seeds") or 0, 0)


def bucket(t):
    # 0 -> 0, 1 -> 1, 2-3 -> 2, 4-7 -> 3, ... (bit length of the seed count)
    return seeders(t).bit_length()


def main():
    if call("/api/v2/auth/login", {"username": USER, "password": PASSWORD}).strip() != "Ok.":
        print("[queue-sort] login rejected", flush=True)
        return 1

    torrents = json.loads(call("/api/v2/torrents/info", {}) or "[]")
    queued = sorted(
        (t for t in torrents if (t.get("priority") or 0) > 0 and (t.get("progress") or 0) < 1),
        key=lambda t: t["priority"],
    )
    if len(queued) < 2:
        print(f"[queue-sort] {len(queued)} queued download(s); nothing to order", flush=True)
        return 0

    # Stable sort on the bucket: same-bucket torrents keep their current order.
    desired = sorted(queued, key=lambda t: -bucket(t))
    if [t["hash"] for t in desired] == [t["hash"] for t in queued]:
        print(f"[queue-sort] {len(queued)} queued downloads already ordered by seeders", flush=True)
        return 0

    # Torrents that move up past at least one other (the rest only shift down).
    rank = {t["hash"]: i for i, t in enumerate(queued)}
    moved = sum(1 for i, t in enumerate(desired) if rank[t["hash"]] > i)
    print(f"[queue-sort] reordering {len(queued)} queued downloads ({moved} move up); top 5 after:", flush=True)
    for t in desired[:5]:
        print(f"[queue-sort]   seeders={seeders(t):<5} {t.get('name', '?')[:70]}", flush=True)
    if DRY_RUN:
        print("[queue-sort] DRY_RUN: no changes sent", flush=True)
        return 0

    # topPrio from the last wanted position up to the first leaves exactly
    # `desired` at the head of the download queue, in order.
    for t in reversed(desired):
        call("/api/v2/torrents/topPrio", {"hashes": t["hash"]})
    print("[queue-sort] done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
