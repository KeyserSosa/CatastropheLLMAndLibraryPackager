"""
title: Offline Library (Kiwix)
author: LocalLLM
version: 1.1.0
description: Search and read the local Kiwix library (Wikipedia, Stack Overflow, DevDocs, etc.) served by kiwix-serve. Works fully offline.
requirements: requests
"""

import asyncio
import html as htmllib
import re
import xml.etree.ElementTree as ET
from typing import Callable, Optional
from urllib.parse import quote, unquote

import requests
from pydantic import BaseModel, Field

# Set by the installer for deployments with separate service and browser origins.
DEPLOYMENT = None
ATOM = "{http://www.w3.org/2005/Atom}"


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|nav|footer|header|table[^>]*class=\"[^\"]*(navbox|metadata|ambox)[^\"]*\")[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?is)<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    text = htmllib.unescape(raw)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


class Tools:
    class Valves(BaseModel):
        KIWIX_URL: str = Field(default="http://localhost:8090", description="Address of kiwix-serve")
        MAX_ARTICLES: int = Field(default=3, description="How many articles to read per search")
        MAX_CHARS_PER_ARTICLE: int = Field(default=6000, description="Characters of each article given to the model")
        TIMEOUT: int = Field(default=20, description="Seconds before a request to kiwix-serve gives up")

    def __init__(self):
        self.valves = self.Valves()
        self.citation = False  # we emit our own citations
        self._books = None

    def _origins(self):
        base = self.valves.KIWIX_URL.rstrip("/")
        return DEPLOYMENT or (base, base)

    def _article_path(self, link, *, public=False):
        service, browser = self._origins()
        if not isinstance(link, str) or re.search(r"[\x00-\x20\x7f?#\\]|%(?![0-9a-fA-F]{2})", link):
            raise ValueError("Invalid library link")
        if link.startswith(browser + "/"):
            link = link[len(browser):]
        elif public:
            raise ValueError("Invalid library origin")
        elif link.startswith(service + "/"):
            link = link[len(service):]
        if not re.fullmatch(r"/content/[^/]+/.+", link):
            raise ValueError("Invalid content path")
        for segment in link.split("/")[2:]:
            decoded = unquote(segment, errors="strict")
            if decoded in ("", ".", "..") or re.search(r"[/\\\x00-\x1f\x7f]|%[0-9a-fA-F]{2}", decoded):
                raise ValueError("Invalid content path")
        return link

    # ---------- helpers ----------
    def _get(self, path: str, **params):
        service, _ = self._origins()
        for _ in range(5):
            r = requests.get(service + path, params=params, timeout=self.valves.TIMEOUT, allow_redirects=False)
            if not 300 <= r.status_code < 400:
                r.raise_for_status()
                return r
            target = r.headers.get("Location", "")
            if not path.startswith("/content/") or not target.startswith(("/content/", service + "/content/")):
                raise ValueError("Unexpected library redirect")
            path = self._article_path(target)
        raise ValueError("Too many library redirects")

    def _catalog(self):
        if self._books is None:
            root = ET.fromstring(self._get("/catalog/v2/entries", count="-1").content)
            books = []
            for e in root.findall(f"{ATOM}entry"):
                link = next((l.get("href") for l in e.findall(f"{ATOM}link") if l.get("type") == "text/html"), "")
                book_id = link.rstrip("/").split("/")[-1]
                books.append({
                    "id": book_id,
                    "title": (e.findtext(f"{ATOM}title") or book_id).strip(),
                    "summary": (e.findtext(f"{ATOM}summary") or "").strip(),
                    "articles": int(e.findtext(f"{ATOM}articleCount") or 0),
                })
            self._books = books
        return self._books

    def _pick_books(self, collection: str):
        books = self._catalog()
        c = (collection or "").strip().lower()
        if c in ("", "all", "everything", "*"):
            return books
        # Topic groups: search several collections at once
        groups = {
            "medical": ["mdwiki", "wikem", "libretexts.org_en_med", "zimgit-medicine", "medicalsciences", "gutenberg_en_lcc-r"],
            "survival": ["zimgit-post-disaster", "zimgit-water", "zimgit-medicine", "zimgit-food", "zimgit-knots", "appropedia", "outdoors"],
            "water": ["zimgit-water", "appropedia", "zimgit-post-disaster", "sustainability"],
            "farming": ["gutenberg_en_lcc-s", "gardening", "appropedia", "sustainability", "libretexts.org_en_bio"],
            "repair": ["ifixit", "mechanics", "diy", "electronics", "libretexts.org_en_workforce", "gutenberg_en_lcc-t", "woodworking"],
            "energy": ["energypedia", "appropedia", "electronics", "engineering"],
            "chemistry": ["libretexts.org_en_chem", "chemistry.stackexchange"],
            "animals": ["pets", "gutenberg_en_lcc-s", "libretexts.org_en_bio"],
            "food": ["zimgit-food", "cooking", "gutenberg_en_lcc-s"],
            "radio": ["ham.stackexchange", "electronics"],
        }
        synonyms = {"medicine": "medical", "health": "medical", "first aid": "medical", "emergency": "medical",
                    "disaster": "survival", "preparedness": "survival", "agriculture": "farming", "gardening": "farming",
                    "livestock": "animals", "veterinary": "animals", "vet": "animals", "mechanical": "repair",
                    "engines": "repair", "generators": "repair", "chem": "chemistry", "cooking": "food", "ham": "radio"}
        g = groups.get(synonyms.get(c, c))
        if g:
            hits = [b for b in books if any(k in b["id"].lower() for k in g)]
            if hits:
                return hits
        aliases = {"so": "stackoverflow", "stack overflow": "stackoverflow", "wiki": "wikipedia",
                   "docs": "devdocs", "documentation": "devdocs", "dictionary": "wiktionary", "wikimed": "mdwiki"}
        tokens = [aliases.get(t, t) for t in aliases.get(c, c).split()]
        def match(b):
            hay = (b["id"] + " " + b["title"]).lower()
            return all(t in hay for t in tokens)
        hits = [b for b in books if match(b)]
        return hits or [b for b in books if b["id"].startswith("wikipedia")]

    def _fulltext(self, book_id: str, query: str, n: int):
        r = self._get("/search", **{"books.name": book_id, "pattern": query, "format": "xml", "pageLength": str(n)})
        root = ET.fromstring(r.content)
        out = []
        for it in root.iter("item"):
            link = it.findtext("link") or ""
            desc = it.find("description")
            out.append({
                "title": (it.findtext("title") or "").strip(),
                "path": link,
                "snippet": " ".join("".join(desc.itertext()).split()) if desc is not None else "",
            })
        return out

    def _title_matches(self, book_id: str, query: str, n: int):
        try:
            data = self._get("/suggest", content=book_id, term=query, count=str(n)).json()
        except Exception:
            return []
        out = []
        for d in data:
            if d.get("kind") == "path" and d.get("path"):
                out.append({"title": d.get("value", ""), "path": f"/content/{book_id}/{quote(d['path'], safe='/')}", "snippet": ""})
        return out

    def _read(self, path: str) -> str:
        return _html_to_text(self._get(path).text)

    async def _status(self, emitter, msg, done=False):
        if emitter:
            await emitter({"type": "status", "data": {"description": msg, "done": done}})

    # ---------- tools the model can call ----------
    async def list_library_collections(self, __event_emitter__: Optional[Callable] = None) -> str:
        """
        List the offline reference collections available in the local library (Wikipedia, Stack Overflow, DevDocs, etc.).
        Use this when unsure which collection to search.
        """
        books = await asyncio.to_thread(self._catalog)
        return "\n".join(f"- {b['title']} (id: {b['id']}, {b['articles']:,} articles)" for b in books)

    async def search_library(
        self,
        query: str,
        collection: str = "wikipedia",
        __event_emitter__: Optional[Callable] = None,
    ) -> str:
        """
        Search the user's OFFLINE library and return the text of the best-matching articles with their local links.
        ALWAYS use this for factual questions (people, places, history, science, dates, numbers) and for programming
        questions, then answer from the returned text and cite the links.
        :param query: A short keyword search, e.g. "Hoboken New Jersey" or "pip externally-managed-environment". Use the main subject's name, not a full question.
        :param collection: Which collection(s) to search. Single collections: "wikipedia" (default, general knowledge), "stackoverflow", "devdocs" (e.g. "devdocs python"), "ifixit", "wiktionary", or any collection name. Topic groups (search several practical collections at once): "medical", "survival", "water", "farming", "repair", "energy", "chemistry", "animals", "food", "radio". Or "all".
        :return: Article text with local URLs to cite.
        """
        try:
            books = await asyncio.to_thread(self._pick_books, collection)
        except Exception as e:
            if DEPLOYMENT:
                return "The offline library is not reachable. Check the library status in the panel."
            return f"The offline library is not reachable at {self.valves.KIWIX_URL} ({e}). Ask the user to run start.sh."

        names = ", ".join(b["title"] for b in books[:4]) + ("…" if len(books) > 4 else "")
        await self._status(__event_emitter__, f"Searching offline library ({names}) for “{query}”")

        n = self.valves.MAX_ARTICLES
        per_book = []
        for b in books[:15]:
            try:
                found = await asyncio.to_thread(self._title_matches, b["id"], query, 2)
                found += await asyncio.to_thread(self._fulltext, b["id"], query, n + 2)
            except Exception:
                continue
            articles = []
            for r in found:
                try:
                    r["path"] = self._article_path(r["path"])
                except ValueError:
                    continue
                r["book"] = b["title"]
                articles.append(r)
            if articles:
                per_book.append(articles)
        # take the best hits from each collection in turn, so one collection doesn't crowd out the rest
        results, seen = [], set()
        for rank in range(max((len(x) for x in per_book), default=0)):
            for lst in per_book:
                if rank < len(lst):
                    key = unquote(lst[rank]["path"]).lower()
                    if key not in seen:
                        seen.add(key)
                        results.append(lst[rank])

        if not results:
            await self._status(__event_emitter__, "No matches in the offline library", True)
            return f"No results for “{query}” in {names}. Try different keywords or another collection."

        _, base = self._origins()
        parts = []
        for r in results[:n]:
            url = base + r["path"]
            await self._status(__event_emitter__, f"Reading “{r['title']}”")
            try:
                text = await asyncio.to_thread(self._read, r["path"])
            except Exception:
                text = r["snippet"]
            text = text[: self.valves.MAX_CHARS_PER_ARTICLE]
            parts.append(f"### {r['title']}  ({r['book']})\nURL: {url}\n\n{text}")
            if __event_emitter__:
                await __event_emitter__({
                    "type": "citation",
                    "data": {
                        "document": [text],
                        "metadata": [{"source": url, "name": r["title"]}],
                        "source": {"name": f"{r['title']} — {r['book']} (offline)", "url": url},
                    },
                })

        others = "\n".join(f"- {r['title']} ({base + r['path']})" for r in results[n:n + 5])
        await self._status(__event_emitter__, f"Read {min(n, len(results))} articles from the offline library", True)
        return (
            "Results from the user's OFFLINE library. Answer using this text and cite the URLs.\n\n"
            + "\n\n---\n\n".join(parts)
            + (f"\n\nOther matches:\n{others}" if others else "")
        )

    async def read_library_article(self, url: str, __event_emitter__: Optional[Callable] = None) -> str:
        """
        Read the full text of one article from the offline library, given its URL (from search_library results).
        :param url: The article URL, e.g. http://localhost:8090/content/wikipedia_en_all_maxi_2026-08/Hoboken,_New_Jersey
        """
        await self._status(__event_emitter__, "Reading article from offline library")
        try:
            path = self._article_path(url, public=True)
            text = await asyncio.to_thread(self._read, path)
        except Exception as e:
            return "Could not read library article" if DEPLOYMENT else f"Could not read {url}: {e}"
        await self._status(__event_emitter__, "Done", True)
        return text[: self.valves.MAX_CHARS_PER_ARTICLE * 3]
