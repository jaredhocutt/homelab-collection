#!/usr/bin/env python3
"""Refresh Tautulli's media info tables, file sizes included.

Tautulli keeps each library's list of titles until someone clicks "Refresh
media info", and only its web page can work out the sizes of shows and artists.
This refreshes every library through the API, then fills in those sizes from
Plex.

Runs in the Tautulli container, by hand or as a Script notification agent.
Tautulli passes the agent its URLs and keys; otherwise they come from
config.ini. Raise the agent's timeout from its default of 30 seconds: a run
that's cut off can leave a library without sizes.

    --dry-run   compare Plex's sizes with Tautulli's and change nothing
"""

import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

CONFIG_FILE = Path(os.environ.get("TAUTULLI_CONFIG", "/config/config.ini"))
PAGE_SIZE = 1000
TIMEOUT = 600
# What to list from Plex for each library type: its episodes or tracks.
# Tautulli gets movie sizes itself.
LEAF_TYPES = {"show": 4, "artist": 10}


def read_config():
    config = {}
    for line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
        if match := re.match(r"\s*(\w+)\s*=\s*(.*?)\s*$", line):
            config.setdefault(match[1].lower(), match[2].strip("\"'"))
    return config


def get_json(url, headers, verify=True):
    context = ssl.create_default_context()
    if not verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", **headers}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as response:
        return json.load(response)


class Tautulli:
    def __init__(self, config):
        port = config.get("http_port", "8181")
        root = config.get("http_root", "").strip("/")
        scheme = "https" if config.get("enable_https") == "1" else "http"
        url = os.environ.get("TAUTULLI_URL") or f"{scheme}://localhost:{port}/{root}"
        self.url = url.rstrip("/")
        self.key = os.environ.get("TAUTULLI_APIKEY") or config["api_key"]

    def call(self, cmd, **params):
        query = urllib.parse.urlencode({"cmd": cmd, **params})
        # Only ever localhost, where its certificate can't match
        result = get_json(
            f"{self.url}/api/v2?{query}", {"X-Api-Key": self.key}, verify=False
        )["response"]
        if result["result"] != "success":
            raise RuntimeError(f"Tautulli {cmd} failed: {result.get('message')}")
        return result["data"]


class Plex:
    def __init__(self, config):
        self.url = (os.environ.get("PLEX_URL") or config["pms_url"]).rstrip("/")
        self.token = os.environ.get("PLEX_TOKEN") or config["pms_token"]
        self.verify = config.get("verify_ssl_cert", "1") != "0"

    def get_sizes(self, section_id, leaf_type):
        """The bytes of each show or artist in a library, by rating key."""
        sizes = defaultdict(int)
        start = 0
        while True:
            query = urllib.parse.urlencode(
                {
                    "type": leaf_type,
                    "X-Plex-Container-Start": start,
                    "X-Plex-Container-Size": PAGE_SIZE,
                }
            )
            page = get_json(
                f"{self.url}/library/sections/{section_id}/all?{query}",
                {"X-Plex-Token": self.token},
                self.verify,
            )["MediaContainer"]
            items = page.get("Metadata", [])
            for item in items:
                sizes[str(item["grandparentRatingKey"])] += sum(
                    int(part.get("size", 0))
                    for media in item.get("Media", [])
                    for part in media.get("Part", [])
                )
            start += len(items)
            total = page["totalSize"]
            if start >= total:
                return sizes
            if not items:
                raise RuntimeError(f"Plex returned {start} of {total} items")


def load_cache(path):
    """A library's saved media info, or an error if its format has changed."""
    cache = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(cache, dict)
        or "last_refreshed" not in cache
        or not isinstance(cache.get("rows"), list)
        or not all({"rating_key", "file_size"} <= row.keys() for row in cache["rows"])
    ):
        raise RuntimeError(f"{path} isn't in the format this script knows")
    return cache


def save_cache(path, cache):
    # Replaced in one step, so Tautulli never reads half a file. As root, the
    # new file needs the old one's owner for Tautulli to keep writing to it.
    temp = path.with_name(f"{path.name}.tmp")
    temp.write_text(json.dumps(cache), encoding="utf-8")
    old = path.stat()
    os.chmod(temp, old.st_mode & 0o777)
    if os.geteuid() == 0:
        os.chown(temp, old.st_uid, old.st_gid)
    os.replace(temp, path)


def total_size(rows):
    return sum(int(row["file_size"] or 0) for row in rows)


def tb(size):
    return f"{size / 1024**4:.2f} TB"


def refresh_library(tautulli, plex, cache_dir, library, dry_run):
    section_id, name = library["section_id"], library["section_name"]
    path = cache_dir / f"media_info_{section_id}.json"
    leaf_type = LEAF_TYPES.get(library["section_type"])
    old_rows = load_cache(path)["rows"] if path.exists() else []
    before = f"{len(old_rows)} titles, {tb(total_size(old_rows))}"

    # Before the refresh, which clears the sizes, so they're only gone briefly
    # and stay as they were if Plex can't answer
    sizes = plex.get_sizes(section_id, leaf_type) if leaf_type else {}
    if leaf_type and old_rows and not sum(sizes.values()):
        raise RuntimeError("Plex gave no file sizes")

    if dry_run:
        if leaf_type:
            print(f"{name}: Plex has {len(sizes)} titles, {tb(sum(sizes.values()))}")
        else:
            print(f"{name}: would only refresh the list")
        print(f"  Tautulli has {before}")
        return

    result = tautulli.call(
        "get_library_media_info", section_id=section_id, refresh="true", length=1
    )
    # Nothing is saved for an empty library, or when Plex didn't answer
    if not result["recordsTotal"]:
        if old_rows:
            raise RuntimeError("Tautulli couldn't get its titles from Plex")
        print(f"{name}: empty")
        return

    cache = load_cache(path)
    if leaf_type:
        for row in cache["rows"]:
            row["file_size"] = sizes.get(str(row["rating_key"])) or row["file_size"]
        save_cache(path, cache)

    rows = cache["rows"]
    print(f"{name}: {len(rows)} titles, {tb(total_size(rows))} (was {before})")
    if missing := [row.get("title") for row in rows if not row["file_size"]]:
        print(f"  No size for {len(missing)}: {', '.join(map(str, missing[:10]))}")


def main():
    # Other arguments are ignored: an agent is passed its subject line as some
    dry_run = "--dry-run" in sys.argv[1:]
    config = read_config()
    tautulli, plex = Tautulli(config), Plex(config)
    cache_dir = Path(config.get("cache_dir") or CONFIG_FILE.parent / "cache")

    failed = False
    for library in tautulli.call("get_library_names"):
        if library["section_type"] not in ("movie", *LEAF_TYPES):
            continue
        try:
            refresh_library(tautulli, plex, cache_dir, library, dry_run)
        except Exception as error:
            failed = True
            print(f"{library['section_name']}: {error}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
