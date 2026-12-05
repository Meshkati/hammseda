#!/usr/bin/env python3
"""Validate Hamseda prompt files (data/prompts/*.jsonl).

Usage:
    python3 scripts/check_prompts.py                 # check every file in data/prompts
    python3 scripts/check_prompts.py --dir some/dir  # check every file in another folder
    python3 scripts/check_prompts.py path/to/x.jsonl # check specific files

When a whole folder is checked, the share of Persian-only prompts is checked too.

Exits non-zero if any error is found. Prints a short summary per file.
The rules here are the written transcription conventions (see
docs/text-guidelines.md); keep the two in sync.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "data" / "prompts"

KINDS = {
    # kind: (min_words, max_words)
    # Only sentences are offered: no recording should outlast Whisper's thirty
    # seconds, and a slip costs the reader one sentence, not a whole text.
    # Longer texts are cut into sentences that name the original as `parent`.
    "sentence": (6, 35),
}
RETIRED_KINDS = {"paragraph", "long"}
REGISTERS = {"formal", "colloquial"}
ID_RE = re.compile(r"^[a-z]+-\d{3}$")

# Hamseda is a code-switching dataset. Sentences cut from a longer text may be
# Persian only, but across the whole set they must stay a minority: the model
# needs to learn where there is no switch, not to forget how to switch.
MAX_PERSIAN_ONLY_SHARE = 0.30

# Words per second when reading code-switched Persian aloud (conservative).
WORDS_PER_SECOND = 2.0

LATIN_WORD = re.compile(r"[A-Za-z]")
DIGITS = re.compile(r"[0-9۰-۹٠-٩]")
ARABIC_LETTERS = re.compile(r"[يكى]")  # ي ك ى
# Anything that is hard or ambiguous to read aloud.
FORBIDDEN = re.compile(r"[/\\#@%&+=*_<>\[\]{}|~^`$\"'()]")
URLISH = re.compile(r"(https?:|www\.|\.com\b|\.ir\b|\.org\b|\.io\b)", re.I)
# A Persian *letter* glued directly to a Latin letter (needs ZWNJ or space).
# Punctuation such as ، ؛ ؟ right after a Latin word is fine.
FA_LETTER = r"[ؠ-يٮ-ۓەۺ-ۿ]"
GLUED = re.compile(rf"[A-Za-z]{FA_LETTER}|{FA_LETTER}[A-Za-z]")
ALLOWED_CHARS = re.compile(
    r"^[؀-ۿA-Za-z\s‌.,،؛:؟?!«»\-]+$"
)


def word_count(text: str) -> int:
    return len(text.split())


def estimate_seconds(text: str) -> int:
    return max(1, round(word_count(text) / WORDS_PER_SECOND))


def check_item(item: dict) -> list[str]:
    errors: list[str] = []
    for key in ("id", "kind", "register", "domain", "text"):
        if not isinstance(item.get(key), str) or not item[key].strip():
            errors.append(f"missing/empty field '{key}'")
    if errors:
        return errors

    text = item["text"]
    if not ID_RE.match(item["id"]):
        errors.append(f"bad id format {item['id']!r} (expected like 'infra-001')")
    if item["kind"] in RETIRED_KINDS:
        errors.append(f"kind {item['kind']!r} is no longer used; cut the text into sentences")
    elif item["kind"] not in KINDS:
        errors.append(f"unknown kind {item['kind']!r}")
    if item["register"] not in REGISTERS:
        errors.append(f"unknown register {item['register']!r}")

    # A sentence cut out of a longer text may be Persian only: the text as a
    # whole is code-switched, and its plain sentences belong to it.
    if "parent" in item:
        if not isinstance(item["parent"], str) or not ID_RE.match(item["parent"]):
            errors.append("'parent' must be the id of the text this sentence was cut from")
        elif item["parent"] == item["id"]:
            errors.append("'parent' can't be the sentence's own id")
    elif not LATIN_WORD.search(text):
        errors.append("no Latin-script (English) word")
    if DIGITS.search(text):
        errors.append("contains digits; write numbers as words")
    if ARABIC_LETTERS.search(text):
        errors.append("contains Arabic ي/ك/ى; use Persian ی/ک")
    if m := FORBIDDEN.search(text):
        errors.append(f"contains forbidden symbol {m.group()!r}")
    if URLISH.search(text):
        errors.append("looks like it contains a URL/domain")
    if m := GLUED.search(text):
        errors.append(f"Persian and Latin letters glued together near {m.group()!r}; use ZWNJ or space")
    if not ALLOWED_CHARS.match(text):
        bad = sorted({c for c in text if not ALLOWED_CHARS.match(c)})
        errors.append(f"unexpected characters {bad!r}")
    if text != text.strip() or "  " in text.replace("\n\n", "\n"):
        errors.append("leading/trailing or double spaces")

    if "\n" in text:
        errors.append("the text must be a single line")

    # Optional credit for the idea behind the text. It is repo metadata only:
    # the site ignores it, so the transcript rules above do not apply to it.
    for key in ("source", "source_url"):
        if key in item and (not isinstance(item[key], str) or not item[key].strip()
                            or "\n" in item[key]):
            errors.append(f"'{key}' must be a non-empty single-line string when present")
    if isinstance(item.get("source_url"), str):
        if "source" not in item:
            errors.append("'source_url' needs a 'source' label")
        if not re.match(r"^https://\S+$", item["source_url"]):
            errors.append("'source_url' must be an https:// URL")

    if item["kind"] in KINDS:
        lo, hi = KINDS[item["kind"]]
        n = word_count(text)
        if not lo <= n <= hi:
            errors.append(f"{n} words; '{item['kind']}' must have {lo}-{hi}")
    return errors


def check_file(path: Path, seen_ids: dict[str, str], seen_texts: dict[str, str],
               persian_only: list[str]) -> int:
    n_errors = 0
    kinds: Counter[str] = Counter()
    registers: Counter[str] = Counter()
    seconds = 0
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        where = f"{path.name}:{lineno}"
        try:
            item = json.loads(line)
        except json.JSONDecodeError as e:
            print(f"  ERROR {where}: invalid JSON ({e})")
            n_errors += 1
            continue
        errs = check_item(item)
        iid = item.get("id", "?")
        if iid in seen_ids:
            errs.append(f"duplicate id (also in {seen_ids[iid]})")
        seen_ids[iid] = where
        norm = re.sub(r"\s+", " ", item.get("text", "")).strip()
        if norm in seen_texts:
            errs.append(f"duplicate text (also in {seen_texts[norm]})")
        seen_texts[norm] = where
        if isinstance(item.get("text"), str) and not LATIN_WORD.search(item["text"]):
            persian_only.append(iid)
        for e in errs:
            print(f"  ERROR {where} [{iid}]: {e}")
        n_errors += len(errs)
        kinds[item.get("kind", "?")] += 1
        registers[item.get("register", "?")] += 1
        seconds += estimate_seconds(item.get("text", ""))
    total = sum(kinds.values())
    print(
        f"{path.name}: {total} items | "
        + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items()))
        + " | "
        + ", ".join(f"{k}={v}" for k, v in sorted(registers.items()))
        + f" | ~{seconds / 60:.0f} min to read | {n_errors} errors"
    )
    return n_errors


def check_persian_only_share(persian_only: list[str], total: int) -> int:
    share = len(persian_only) / total if total else 0.0
    print(f"Persian-only prompts: {len(persian_only)} of {total} ({share:.0%})")
    if share > MAX_PERSIAN_ONLY_SHARE:
        print(f"  ERROR: Persian-only prompts are more than {MAX_PERSIAN_ONLY_SHARE:.0%} "
              "of the set; drop some or add code-switched sentences")
        return 1
    return 0


def main(argv: list[str]) -> int:
    whole_set = not argv or argv[0] == "--dir"
    if argv and argv[0] == "--dir":
        if len(argv) != 2:
            print("usage: check_prompts.py --dir FOLDER")
            return 2
        files = sorted(Path(argv[1]).glob("*.jsonl"))
    else:
        files = [Path(a) for a in argv] or sorted(PROMPTS_DIR.glob("*.jsonl"))
    if not files:
        print("no prompt files found")
        return 1
    seen_ids: dict[str, str] = {}
    seen_texts: dict[str, str] = {}
    persian_only: list[str] = []
    total_errors = sum(check_file(f, seen_ids, seen_texts, persian_only) for f in files)
    if whole_set:
        total_errors += check_persian_only_share(persian_only, len(seen_ids))
    print(f"TOTAL: {len(seen_ids)} prompts, {total_errors} errors")
    return 1 if total_errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
