"""Downloads free reference PDFs into documents/ (from the publishers' own sites).
Starting the chat loads everything in documents/ into its "Offline Documents" collection.
Safe to re-run: skips files you already have. You can drop your own PDFs anywhere under documents/."""
import glob
import os

from . import paths
from .util import capture, curl_bin, human, logged, now, say

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/17.0 Safari/605.1.15")


class _Fetcher:
    def __init__(self):
        self.got = self.miss = 0

    @staticmethod
    def is_pdf(path):
        try:
            with open(path, "rb") as f:
                return f.read(4) == b"%PDF"
        except OSError:
            return False

    def fetch(self, url, out):
        if self.is_pdf(out):
            return True
        os.makedirs(os.path.dirname(out), exist_ok=True)
        rc, _ = capture([curl_bin(), "-fsL", "-A", UA, "--retry", "3", "--retry-delay", "5", "-m", "600",
                         "-o", out + ".part", url], timeout=2400)
        if rc == 0 and self.is_pdf(out + ".part"):
            os.replace(out + ".part", out)
            self.got += 1
            return True
        try:
            os.remove(out + ".part")
        except FileNotFoundError:
            pass
        return False

    def one(self, title, url, folder):
        out = os.path.join(paths.DOCS, folder, title + ".pdf")
        if self.is_pdf(out):
            say(f"== have: {title}")
        elif self.fetch(url, out):
            say(f"OK  {title}")
        else:
            say(f"!!  couldn't get: {title}  ({url})")
            self.miss += 1

    def hesperian(self, title, code, folder, years, named, maxch):
        """Hesperian books are published as one PDF per chapter: <base>_<part>.pdf"""
        year = None
        for y in years:
            rc, _ = capture([curl_bin(), "-fsIL", "-A", UA, "-m", "30", "-o", os.devnull,
                             f"https://hesperian.org/wp-content/uploads/pdf/en_{code}_{y}/en_{code}_{y}_fm.pdf"],
                            timeout=60)
            if rc == 0:
                year = y
                break
        if not year:
            say(f"!!  couldn't find {title} on hesperian.org")
            self.miss += 1
            return False
        base = f"https://hesperian.org/wp-content/uploads/pdf/en_{code}_{year}/en_{code}_{year}"
        say(f">> {title} ({year} edition)")
        n = 0
        width = len(str(maxch))
        for part in named + [str(i).zfill(width) for i in range(maxch + 1)]:
            if self.fetch(f"{base}_{part}.pdf", os.path.join(paths.DOCS, folder, f"{title} ({year}) - {part}.pdf")):
                n += 1
        say(f"    {n} parts")
        return n > 0


def get_documents():
    paths.ensure_dirs(paths.DOCS, paths.LOGS)
    with logged("documents.log"):
        say(f"=== documents {now()} ===")
        f = _Fetcher()
        # Hesperian (free for non-commercial use; credit Hesperian Health Guides)
        if not f.hesperian("Where There Is No Doctor", "wtnd", "Where There Is No Doctor",
                           [2027, 2026, 2025, 2024, 2023, 2022, 2020],
                           "fm intro gp w vocab resc index bm ob".split(), 45):
            f.one("Where There Is No Doctor (2009, full book)",
                  "https://www.pseau.org/outils/ouvrages/hesperian_where_there_is_no_doctor.pdf",
                  "Where There Is No Doctor")
        f.hesperian("A Community Guide to Environmental Health", "cgeh", "Community Guide to Environmental Health",
                    [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2016, 2015, 2012],
                    "fm intro appa appb resc index bm ob".split(), 30)
        # US military manuals (all marked "Approved for public release; distribution is unlimited")
        army = "US Army manuals"
        f.one("ATP 4-02.11 Casualty Response, Tactical Combat Casualty Care, and First Aid (2026)",
              "https://armypubs.army.mil/epubs/DR_pubs/DR_a/ARN46159-ATP_4-02.11-000-WEB-1.pdf", army)
        f.one("FM 4-25.11 First Aid (2002)", "https://irp.fas.org/doddir/milmed/first.pdf", army)
        f.one("FM 21-76 Survival (1992, USMC MCRP 3-02F edition)",
              "https://archive.org/download/MManuals/UsMarineCorps-Survival-Mcrp3-02f.pdf", army)
        f.one("FM 21-76-1 Survival, Evasion, and Recovery (1999)", "https://irp.fas.org/doddir/army/fm21-76-1.pdf", army)
        f.one("TB MED 577 Sanitary Control and Surveillance of Field Water Supplies (2010)",
              "https://www.med.navy.mil/Portals/62/Documents/BUMED/Directives/All%20Pubs/5010-10.pdf", army)
        pdfs = glob.glob(os.path.join(paths.DOCS, "**", "*.pdf"), recursive=True)
        size = sum(os.path.getsize(p) for p in pdfs)
        say(f"=== done: {f.got} new file(s), {f.miss} problem(s). Total: {len(pdfs)} PDFs, {human(size)} ===")
        say("Start the chat (or restart it) to load new documents into it.")
    return 0
