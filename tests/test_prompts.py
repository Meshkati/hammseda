import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.prompts import estimate_seconds, load_prompt_files

ROOT = Path(__file__).resolve().parent.parent


def prompt_line(**fields) -> str:
    prompt = {"id": "good-001", "kind": "sentence", "register": "formal", "text": "متن"}
    prompt.update(fields)
    return json.dumps(prompt, ensure_ascii=False)


def write_jsonl(path: Path, *lines: str) -> None:
    path.write_text("\n".join(lines), encoding="utf-8")


# ------------------------------------------------------------ reading time

def test_reading_time_assumes_two_words_per_second():
    # given
    ten_words = " ".join(["word"] * 10)
    # when
    seconds = estimate_seconds(ten_words)
    # then
    assert seconds == 5


def test_reading_time_is_at_least_one_second():
    # given
    one_word = "سلام"
    # when
    seconds = estimate_seconds(one_word)
    # then
    assert seconds == 1


# ------------------------------------------------------------ prompt files

def test_prompt_text_is_trimmed(tmp_path):
    # given
    write_jsonl(tmp_path / "test.jsonl", prompt_line(text="  متن  "))
    # when
    prompts = load_prompt_files(tmp_path)
    # then
    assert prompts[0]["text"] == "متن"


def test_prompt_without_domain_takes_the_file_name(tmp_path):
    # given
    write_jsonl(tmp_path / "office.jsonl", prompt_line())
    # when
    prompts = load_prompt_files(tmp_path)
    # then
    assert prompts[0]["domain"] == "office"


def test_line_that_is_not_json_is_skipped(tmp_path):
    # given
    write_jsonl(tmp_path / "test.jsonl", "{not json", prompt_line(id="good-001"))
    # when
    prompts = load_prompt_files(tmp_path)
    # then
    assert [p["id"] for p in prompts] == ["good-001"]


@pytest.mark.parametrize("bad_fields", [
    pytest.param({"id": None}, id="no-id"),
    pytest.param({"text": "   "}, id="blank-text"),
    pytest.param({"kind": "poem"}, id="unknown-kind"),
    pytest.param({"register": "slang"}, id="unknown-register"),
])
def test_malformed_prompt_is_skipped(tmp_path, bad_fields):
    # given
    write_jsonl(tmp_path / "test.jsonl",
                prompt_line(**{"id": "bad-001", **bad_fields}), prompt_line(id="good-001"))
    # when
    prompts = load_prompt_files(tmp_path)
    # then
    assert [p["id"] for p in prompts] == ["good-001"]


def test_repository_prompt_files_follow_the_text_guidelines():
    # given: the real prompt files in data/prompts
    checker = ROOT / "scripts" / "check_prompts.py"
    # when
    result = subprocess.run([sys.executable, str(checker)], capture_output=True, text=True)
    # then
    assert result.returncode == 0, result.stdout[-3000:]


# ------------------------------------------------------- guideline checker
# scripts/check_prompts.py, run on a single file the way a contributor runs it.

ENGLISH = "لطفاً این فایل را پیش از جلسه برای همه share کنید."
PERSIAN_ONLY = "لطفاً این فایل را پیش از جلسه برای همه بفرستید."


def check(tmp_path, **fields) -> subprocess.CompletedProcess:
    prompt = {"id": "office-900", "domain": "office", "kind": "sentence",
              "register": "formal", "text": ENGLISH, **fields}
    write_jsonl(tmp_path / "office.jsonl", json.dumps(prompt, ensure_ascii=False))
    checker = ROOT / "scripts" / "check_prompts.py"
    return subprocess.run([sys.executable, str(checker), str(tmp_path / "office.jsonl")],
                          capture_output=True, text=True)


def test_checker_accepts_a_sentence_with_an_english_word(tmp_path):
    # when
    result = check(tmp_path)
    # then
    assert result.returncode == 0, result.stdout


def test_checker_refuses_a_sentence_without_an_english_word(tmp_path):
    # when
    result = check(tmp_path, text=PERSIAN_ONLY)
    # then
    assert "no Latin-script" in result.stdout


def test_checker_accepts_a_persian_only_sentence_cut_from_a_longer_text(tmp_path):
    # when
    result = check(tmp_path, text=PERSIAN_ONLY, parent="office-036")
    # then
    assert result.returncode == 0, result.stdout


def test_checker_refuses_a_parent_that_is_not_a_prompt_id(tmp_path):
    # when
    result = check(tmp_path, parent="the email paragraph")
    # then
    assert "'parent' must be the id" in result.stdout


@pytest.mark.parametrize("kind", ["paragraph", "long"])
def test_checker_refuses_texts_longer_than_a_sentence(tmp_path, kind):
    # when
    result = check(tmp_path, kind=kind)
    # then
    assert "no longer used" in result.stdout
