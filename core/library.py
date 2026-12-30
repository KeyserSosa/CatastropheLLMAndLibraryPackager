"""Offline library: downloads Kiwix ZIM files into library/, newest version of each.
Resumable and incremental: run any time; it only fetches items with a newer release, keeps resuming
dropped transfers, and removes an old version only after the new one is complete."""
import glob
import hashlib
import os
import re
import stat
import subprocess
import time

from . import compose, paths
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
    with open(path, encoding="utf-8") as stream:
        for line in stream:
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


def _checked_zim(stream):
    stream.seek(0)
    header = stream.read(80)
    if len(header) != 80 or header[:4] != b'ZIM\x04' or header[4:6] not in (b'\x05\x00', b'\x06\x00'):
        return False
    offset = int.from_bytes(header[72:80], 'little')
    if offset < 80 or offset + 16 != os.fstat(stream.fileno()).st_size:
        return False
    digest = hashlib.md5(header, usedforsecurity=False)
    remaining = offset - 80
    while remaining:
        chunk = stream.read(min(remaining, 1024 * 1024))
        if not chunk:
            return False
        digest.update(chunk)
        remaining -= len(chunk)
    return stream.read(16) == digest.digest()


def _provision(item, listings):
    folder, _, choices = item.partition('|')
    prefixes = choices.split(',')
    if not all(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', part) for part in [folder, *prefixes]):
        raise ValueError('unsafe collection path')
    with os.scandir(paths.LIB) as entries:
        for entry in entries:
            if any(re.fullmatch(re.escape(p) + r'[0-9]{4}-[0-9]{2}\.zim', entry.name) for p in prefixes):
                if not entry.is_file(follow_symlinks=False):
                    raise ValueError('unsafe existing collection')
                say(f'== already present: {entry.name}; upgrades are manual')
                return False
    if folder not in listings:
        listings[folder] = fetch_text(f'{BASE}/{folder}/', timeout=120)
    if listings[folder] is None:
        raise ValueError('cannot list folder (offline?)')
    name, _ = latest_file(listings[folder], prefixes)
    if not name:
        raise ValueError('not found')
    dest = os.path.join(paths.LIB, name)
    part = dest + '.part'
    # Keep curl on the opened inode, never a path it could truncate or follow.
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(part, flags, 0o644), 'a+b') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('unsafe partial file')
        say(f'>> downloading {name}')
        for attempt in range(1, 51):
            offset = stream.seek(0, os.SEEK_END)
            cmd = [curl_bin(), '-q', '-fsSL', '--http1.1', '--speed-limit', '10240', '--speed-time', '120',
                   '-C', str(offset), f'{BASE}/{folder}/{name}']
            result = subprocess.run(cmd, stdout=stream, stderr=subprocess.PIPE)
            if result.returncode == 0:
                break
            if result.returncode not in (18, 28, 56) or attempt == 50:
                raise ValueError(f'{name} incomplete (curl {result.returncode}); check partial file and retry')
            say(f'{name}: connection dropped (attempt {attempt}), resuming in 30s...')
            time.sleep(30)
        say(f'Checking {name}')
        if not _checked_zim(stream):
            raise ValueError(f'invalid ZIM header or checksum; move {name}.part aside and retry')
        if not os.path.samestat(info, os.lstat(part)):
            raise ValueError('partial file changed')
        # Link fails if another writer has already published this version.
        os.link(part, dest, follow_symlinks=False)
        os.unlink(part)
    say(f'OK {name}')
    return True


def download(items_file=None, reload=False):
    """Compose provisions missing collections only; native downloads track updates."""
    managed = compose.enabled()
    src = items_file if items_file and os.path.isfile(items_file) else None
    if not managed and not src and os.path.isfile(paths.LIBRARY_SELECTION):
        src = paths.LIBRARY_SELECTION
    if managed and (not src or os.path.islink(src) or os.path.islink(paths.LIB)):
        say("Select collections before downloading.")
        return 1
    failed = False
    paths.ensure_dirs(paths.LIB, paths.LOGS)
    if not managed and pid_running("library"):
        say("A library download is already running.")
        return 0
    if not managed:
        write_pid("library")
    try:
        with logged("library.log"):
            items = read_items_file(src) if src else DEFAULT_ITEMS
            if managed and not items:
                say("Select collections before downloading.")
                return 1
            if src:
                say(f"Using list: {src} ({len(items)} collections)")
            if not managed:
                current().keep_awake(os.getpid())
            updated = False
            listings = {}
            for item in items:
                if managed:
                    try:
                        updated |= _provision(item, listings)
                    except (OSError, ValueError) as error:
                        failed = True
                        say(f'!! {item.partition("|")[2] or item}: {error}')
                    continue
                folder, prefixes = item.split("|", 1)
                if folder not in listings:
                    listings[folder] = fetch_text(f"{BASE}/{folder}/", timeout=120)
                listing = listings[folder]
                if listing is None:
                    failed = True
                    say(f"!! cannot list {folder} (offline?)")
                    continue
                f, prefix = latest_file(listing, prefixes.split(","))
                if not f:
                    failed = True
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
                    failed = True
                    say(f"!! {f} incomplete; re-run to resume")
            size = (lambda path: os.lstat(path).st_size) if managed else os.path.getsize
            total = sum(size(os.path.join(paths.LIB, x)) for x in os.listdir(paths.LIB))
            say(f"=== library pass done {now()} ===")
            say(f"{human(total)}\t{paths.LIB}")
            if updated and not managed:
                open(UPDATED_FLAG, "w").close()
    finally:
        if not managed:
            clear_pid("library")
    if managed:
        if updated:
            say("To serve changed collections run: docker compose restart kiwix")
        return int(failed)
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
