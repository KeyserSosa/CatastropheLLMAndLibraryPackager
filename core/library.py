"""Offline library: downloads Kiwix ZIM files into library/, newest version of each.
Resumable and incremental: run any time; it only fetches items with a newer release, keeps resuming
dropped transfers, and removes an old version only after the new one is complete."""
import glob
import os
import re
import time

from . import paths
from .platform import current
from .util import (clear_pid, curl_bin, fetch_text, human, logged, now, pid_running, run, say,
                   write_pid)

BASE = os.environ.get("LOCALLLM_KIWIX_BASE", "https://download.kiwix.org/zim")
UPDATED_FLAG = os.path.join(paths.LOGS, ".library-updated")

# "folder|prefix[,fallback-prefix]". The control panel's choices (library-selection.txt) replace this.
DEFAULT_ITEMS = [
    # General knowledge
    "wikipedia|wikipedia_en_all_maxi_,wikipedia_en_all_nopic_",   # full English Wikipedia (~110 GB with pictures)
    "wiktionary|wiktionary_en_all_maxi_,wiktionary_en_all_nopic_",
    "wikibooks|wikibooks_en_all_maxi_,wikibooks_en_all_nopic_",
    "ifixit|ifixit_en_all_",
    # Programming Q&A
    "stack_exchange|stackoverflow.com_en_all_",
    "stack_exchange|superuser.com_en_all_",
    "stack_exchange|unix.stackexchange.com_en_all_",
    "stack_exchange|apple.stackexchange.com_en_all_",
    "stack_exchange|gamedev.stackexchange.com_en_all_",
    "stack_exchange|electronics.stackexchange.com_en_all_",
    "stack_exchange|arduino.stackexchange.com_en_all_",
    "stack_exchange|retrocomputing.stackexchange.com_en_all_",
    "stack_exchange|codereview.stackexchange.com_en_all_",
    # Language / framework docs (DevDocs, small)
    *[f"devdocs|devdocs_en_{x}_" for x in (
        "python javascript typescript node react react-native html css dom git bash c cpp rust go "
        "kotlin docker sqlite postgresql numpy pandas markdown").split()],
    # Preparedness: medicine, water, food, farming, repair, chemistry
    "other|mdwiki_en_all_maxi_,mdwiki_en_all_nopic_",
    "other|wikem_en_all_maxi_",
    "libretexts|libretexts.org_en_med_",
    "libretexts|libretexts.org_en_chem_",
    "libretexts|libretexts.org_en_bio_",
    "libretexts|libretexts.org_en_eng_",
    "libretexts|libretexts.org_en_workforce_",
    "libretexts|libretexts.org_en_geo_",
    "other|appropedia_en_all_maxi_,appropedia_en_all_nopic_",
    "other|energypedia_en_all_maxi_,energypedia_en_all_nopic_",
    "other|zimgit-post-disaster_en_",
    "other|zimgit-water_en_",
    "other|zimgit-medicine_en_",
    "other|zimgit-food-preparation_en_",
    "other|zimgit-knots_en_",
    "wikiversity|wikiversity_en_all_maxi_,wikiversity_en_all_nopic_",
    *[f"stack_exchange|{x}.stackexchange.com_en_all_" for x in (
        "diy mechanics gardening cooking chemistry biology medicalsciences outdoors sustainability ham "
        "engineering physics pets woodworking").split()],
    # Project Gutenberg shelves (agriculture, technology, medicine)
    "gutenberg|gutenberg_en_lcc-s_",
    "gutenberg|gutenberg_en_lcc-t_",
    "gutenberg|gutenberg_en_lcc-r_",
    # Misc
    "other|archlinux_en_all_maxi_",
]


def read_items_file(path):
    items = []
    for line in open(path, encoding="utf-8"):
        line = re.sub(r"\s", "", line.split("#", 1)[0])
        if line:
            items.append(line)
    return items


def zims():
    return sorted(glob.glob(os.path.join(paths.LIB, "*.zim")))


def latest_file(listing, prefixes):
    for p in prefixes:
        found = sorted(set(re.findall(re.escape(p) + r"[0-9]{4}-[0-9]{2}\.zim", listing)))
        if found:
            return found[-1], p
    return None, None


def _download(url, out):
    """curl with resume; keeps resuming after drops (mirrors cut long transfers). True when complete."""
    for attempt in range(1, 51):
        rc = run([curl_bin(), "-fsSL", "--http1.1", "--retry", "10", "--retry-delay", "15", "--retry-all-errors",
                  "--speed-limit", "10240", "--speed-time", "120", "-C", "-", "-o", out, url])
        if rc == 0:
            return True
        say(f"   connection dropped (attempt {attempt}), resuming in 30s...")
        time.sleep(30)
    return False


def download(items_file=None, reload=False):
    """Downloads the library. Returns 0 (also when some items were skipped)."""
    paths.ensure_dirs(paths.LIB, paths.LOGS)
    if pid_running("library"):
        say("A library download is already running.")
        return 0
    write_pid("library")
    try:
        with logged("library.log"):
            items, src = DEFAULT_ITEMS, None
            if items_file and os.path.isfile(items_file):
                src = items_file
            elif os.path.isfile(paths.LIBRARY_SELECTION):
                src = paths.LIBRARY_SELECTION
            if src:
                items = read_items_file(src)
                say(f"Using list: {src} ({len(items)} collections)")
            current().keep_awake(os.getpid())
            updated = False
            listings = {}
            for item in items:
                folder, prefixes = item.split("|", 1)
                if folder not in listings:
                    listings[folder] = fetch_text(f"{BASE}/{folder}/", timeout=120)
                listing = listings[folder]
                if listing is None:
                    say(f"!! cannot list {folder} (offline?)")
                    continue
                f, prefix = latest_file(listing, prefixes.split(","))
                if not f:
                    say(f"-- not found: {folder}/{prefixes}")
                    continue
                dest = os.path.join(paths.LIB, f)
                if os.path.exists(dest):
                    say(f"== up to date: {f}")
                    continue
                say(f">> downloading {f}")
                if _download(f"{BASE}/{folder}/{f}", dest + ".part"):
                    os.replace(dest + ".part", dest)
                    say(f"OK {f}")
                    updated = True
                    for old in glob.glob(os.path.join(paths.LIB, glob.escape(prefix) + "*.zim")):
                        if old != dest:
                            os.remove(old)
                            say(f"   removed old {os.path.basename(old)}")
                else:
                    say(f"!! {f} incomplete; re-run to resume")
            total = sum(os.path.getsize(os.path.join(paths.LIB, x)) for x in os.listdir(paths.LIB))
            say(f"=== library pass done {now()} ===")
            say(f"{human(total)}\t{paths.LIB}")
            if updated:
                open(UPDATED_FLAG, "w").close()
    finally:
        clear_pid("library")
    if reload:
        from .services import start_library
        start_library()
    return 0


def downloading():
    """True if a library download is running (from the panel, a script, or the monthly sync)."""
    return bool(pid_running("library")) or current().any_matching("download-library.sh")


def stop_download():
    from .util import kill, read_pid
    kill(read_pid("library"))
    clear_pid("library")
    current().kill_matching("download-library.sh")
