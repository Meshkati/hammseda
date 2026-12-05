"""Versioned addresses for the files in web/, so a deploy reaches every browser.

Every reference to a file under /static/ in the HTML, CSS and JS is rewritten to
carry a hash of that file's content: "/static/js/record.js" becomes
"/static/js/record.js?v=3f9a1c2b". A file whose content didn't change keeps its
address, so browsers keep it cached for a year without asking; a changed file
gets a new address, so the very next page load fetches it.

The pages themselves are never cached without asking (see main.py): they are
small, and they are what points at the new addresses.

A file's version covers the files it imports, because their versioned
addresses are part of its rewritten text: when telegram.js changes, the
import line in common.js changes too, so common.js gets a new version, and so
on up to the page.
"""
from __future__ import annotations

import hashlib
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path

# Files whose text may name other files and is rewritten before serving.
TEXT_SUFFIXES = {".html", ".css", ".js", ".svg"}
# "/static/js/common.js". Always applied to the files as written, which never
# carry a version themselves.
STATIC_REF = re.compile(r"/static/([A-Za-z0-9_./-]+)")
VERSION_LEN = 10


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:VERSION_LEN]


@dataclass(frozen=True)
class Asset:
    path: Path
    version: str
    media_type: str
    body: bytes | None  # rewritten text; None for binary files, served from disk


class Assets:
    """The files of web/, with their versions. Reloads itself when a file changes."""

    def __init__(self, web_dir: Path) -> None:
        self.web_dir = web_dir
        self._stamp: tuple = ()
        self._assets: dict[str, Asset] = {}
        self._pages: dict[str, str] = {}
        self.refresh()

    # -------------------------------------------------------------- loading

    def _files(self) -> list[Path]:
        return sorted(p for p in self.web_dir.rglob("*") if p.is_file() and not p.name.startswith("."))

    def refresh(self) -> None:
        """Re-read web/ if any file was added, removed or edited since last time.

        In production the files only change with a deploy (which restarts the
        app); this keeps local development working without restarts."""
        files = self._files()
        stamp = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files)
        if stamp == self._stamp:
            return
        raw = {p.relative_to(self.web_dir).as_posix(): p for p in files}
        texts = {
            name: path.read_text(encoding="utf-8")
            for name, path in raw.items()
            if path.suffix in TEXT_SUFFIXES
        }
        versions = {name: _hash(path.read_bytes()) for name, path in raw.items() if name not in texts}
        rewritten: dict[str, str] = {}
        # Settle the text files' versions: each pass can change a file's text
        # because a file it names got a new version. Imports don't form cycles,
        # so this ends within as many passes as the longest import chain.
        for _ in range(len(texts) + 1):
            changed = False
            for name, text in texts.items():
                body = self._rewrite(text, versions)
                version = _hash(body.encode("utf-8"))
                if versions.get(name) != version:
                    versions[name], changed = version, True
                rewritten[name] = body
            if not changed:
                break
        else:  # pragma: no cover - only with an import cycle
            raise RuntimeError("web/ files refer to each other in a cycle")

        self._assets = {
            name: Asset(
                path=path,
                version=versions[name],
                media_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
                body=rewritten[name].encode("utf-8") if name in rewritten else None,
            )
            for name, path in raw.items()
        }
        self._pages = {name: body for name, body in rewritten.items() if name.endswith(".html")}
        self._stamp = stamp

    @staticmethod
    def _rewrite(text: str, versions: dict[str, str]) -> str:
        def versioned(m: re.Match) -> str:
            version = versions.get(m.group(1))
            return f"{m.group(0)}?v={version}" if version else m.group(0)

        return STATIC_REF.sub(versioned, text)

    # -------------------------------------------------------------- lookups

    def get(self, name: str) -> Asset | None:
        return self._assets.get(name)

    def page(self, name: str) -> str:
        self.refresh()
        return self._pages[name]

    def url(self, name: str) -> str:
        return f"/static/{name}?v={self._assets[name].version}"
