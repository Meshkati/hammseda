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
