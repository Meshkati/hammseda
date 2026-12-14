"""Private reading review, through the API and the same admin operations as production."""
import hashlib
import json
from contextlib import closing

import pytest

from app.db import connect, init_db
from app.qc import COOKIE
from app.qc_admin import account, export_reviews, import_course, prepare_course
from .support import FAKE_WEBM, record_clip, vote

HEADERS = {"X-QC": "1"}
PASSWORD = "only-for-tests-123"


@pytest.fixture
def panel(make_client):
    with make_client(public_url="http://testserver", votes_to_decide=1) as client:
        yield client


@pytest.fixture
def db(panel, tmp_path):
    with closing(connect(tmp_path / "var" / "hamseda.sqlite3")) as db:
        yield db


@pytest.fixture
def course(panel, tmp_path, db):
    examples = [{"id": record_clip(panel), "sha256": hashlib.sha256(FAKE_WEBM).hexdigest(),
                 "answer": "no", "reason": "نمونهٔ تمرینی متفاوت"} for _ in range(10)]
    import_course(db, tmp_path / "var" / "audio", json.dumps(examples))
    return examples


def post(client, path, **fields):
    return client.post("/qc/" + path, headers=HEADERS, json=fields)


def login(client, db, username="first"):
    account(db, "add", username, PASSWORD)
    response = post(client, "login", username=username, password=PASSWORD)
    assert response.is_success, response.text


def finish_practice(client):
    task = post(client, "next").json()
    for i in range(10):
        assert task["phase"] == "practice" and task["number"] == i + 1
        assert post(client, task["token"] + "/answer", answer="yes").is_success
        task = post(client, task["token"] + "/continue").json()
    return task


@pytest.mark.parametrize("path", ["/", "/validate", "/about", "/openapi.json"])
def test_public_surfaces_do_not_link_to_qc(panel, path):
    # given a public page or the API schema
    # when
    page = panel.get(path)
    # then
    assert "/qc" not in page.text


def test_anonymous_visitors_only_get_a_noncacheable_login_page(panel):
    # given no reviewer cookie
    # when
    page = panel.get("/qc")
    # then
    assert 'type="password"' in page.text
    assert "no-store" in page.headers["cache-control"]
    assert "noindex" in page.headers["x-robots-tag"]


@pytest.mark.parametrize("path,method", [
    ("next", "POST"), ("abc/audio", "GET"), ("abc/answer", "POST"),
    ("abc/continue", "POST"), ("abc/undo", "POST"), ("review.js", "GET"),
])
def test_qc_data_requires_a_session(panel, path, method):
    # given no reviewer cookie
    # when
    result = panel.request(method, "/qc/" + path, headers=HEADERS, json={"answer": "yes"})
    # then
    assert result.status_code == 401


def test_login_requires_correct_password(panel, db):
    # given
    account(db, "add", "first", PASSWORD)
    # when
    result = post(panel, "login", username="first", password="incorrect")
    # then
    assert result.status_code == 401 and COOKIE not in panel.cookies


def test_production_cookie_is_secure_and_scoped_to_qc(client, tmp_path):
    # given
    with closing(connect(tmp_path / "var" / "hamseda.sqlite3")) as db:
        account(db, "add", "qc", PASSWORD)
    # when
    result = post(client, "login", username="qc", password=PASSWORD)
    # then
    header = result.headers["set-cookie"].lower()
    assert all(part in header for part in ("secure", "httponly", "samesite=strict", "path=/qc"))


def test_plain_form_posts_cannot_mutate_review_state(panel, db):
    # given
    login(panel, db)
    # when
    result = panel.post("/qc/logout")
    # then
    assert result.status_code == 403


@pytest.mark.parametrize("action", ["disable", "passwd", "logout", "expiry"])
def test_revoked_sessions_cannot_be_replayed(panel, db, action):
    # given
    login(panel, db)
    token = panel.cookies[COOKIE]
    if action == "logout":
        post(panel, "logout")
    elif action == "expiry":
        db.execute("UPDATE qc_sessions SET expires=0")
    else:
        account(db, action, "first", "a-new-test-password")
    # when
    result = panel.post("/qc/next", headers={**HEADERS, "Cookie": f"{COOKIE}={token}"})
    # then
    assert result.status_code == 401


def test_live_work_is_closed_without_ten_examples(panel, db):
    # given
    record_clip(panel)
    login(panel, db)
    # when
    result = post(panel, "next")
    # then
    assert result.status_code == 503


def test_import_rejects_changed_audio_before_installing_answers(panel, db, tmp_path):
    # given
    examples = [{"id": record_clip(panel), "sha256": "0" * 64, "answer": "yes"} for _ in range(10)]
    # when
    with pytest.raises(ValueError, match="Audio changed"):
        import_course(db, tmp_path / "var" / "audio", json.dumps(examples))
    # then
    assert not db.execute("SELECT 1 FROM qc_examples").fetchone()


def test_practice_hides_the_key_until_review_and_resumes_feedback(panel, db, course):
    # given
    login(panel, db)
    task = post(panel, "next").json()
    assert set(task) == {"phase", "number", "total", "text", "token", "duration_ms"}
    # when
    post(panel, task["token"] + "/answer", answer="unsure")
    # then
    assert post(panel, "next").json()["feedback"] == {
        "answer": "unsure", "expected": "no", "reason": course[0]["reason"],
    }


def test_practice_cannot_be_skipped(panel, db, course):
    # given
    login(panel, db)
    task = post(panel, "next").json()
    # when
    response = post(panel, task["token"] + "/continue")
    # then
    assert response.status_code == 409 and post(panel, "next").json() == task


def test_rejected_example_audio_is_limited_to_the_assigned_reviewer(panel, db, course):
    # given
    vote(panel, course[0]["id"], "community-1", is_valid=False)
    login(panel, db)
    token = post(panel, "next").json()["token"]
    url = f"/qc/{token}/audio"
    assert panel.get(url).content == FAKE_WEBM
    # when
    login(panel, db, "second")
    # then
    assert panel.get(url).status_code == 409
    assert panel.get("/api/recordings/" + course[0]["id"] + "/audio").status_code == 404


def test_reviewer_only_sees_live_non_rejected_clips_after_practice(panel, db, course):
    # given
    vote(panel, record_clip(panel), "community-1", is_valid=False)
    record_clip(panel, prompt_id="office-001")
    login(panel, db)
    # when
    task = finish_practice(panel)
    # then
    assert task["phase"] == "review" and task["total"] == 1
    assert set(task) == {"phase", "number", "total", "text", "token", "duration_ms"}


def test_live_review_cannot_be_submitted_twice_from_two_tabs(panel, db, course):
    # given
    record_clip(panel)
    login(panel, db)
    token = finish_practice(panel)["token"]
    assert post(panel, "next").json()["token"] == token
    post(panel, token + "/answer", answer="no")
    # when
    stale = post(panel, token + "/answer", answer="yes")
    # then
    assert stale.status_code == 409
    assert next(export_reviews(db))["no"] == 1


def test_newly_rejected_task_is_no_longer_available(panel, db, course):
    # given
    clip = record_clip(panel)
    login(panel, db)
    token = finish_practice(panel)["token"]
    # when
    vote(panel, clip, "community-1", is_valid=False)
    # then
    assert post(panel, token + "/answer", answer="yes").status_code == 409
    assert post(panel, "next").json() == {"phase": "done"}


def test_private_votes_do_not_change_the_public_recording(panel, db, course):
    # given
    clip = record_clip(panel)
    vote(panel, clip, "community-1")
    login(panel, db)
    token = finish_practice(panel)["token"]
    # when
    post(panel, token + "/answer", answer="no")
    # then
    public = db.execute("SELECT status,up_votes,down_votes FROM recordings WHERE id=?", (clip,))
    assert tuple(public.fetchone()) == ("approved", 1, 0)


@pytest.mark.parametrize("second,expected", [
    ("yes", "yes"), ("no", "disagreement"), ("unsure", "needs_reviewer"),
])
def test_reviewers_get_independent_queues_and_only_conclusive_votes_count(panel, db, course, second, expected):
    # given
    record_clip(panel)
    login(panel, db)
    first = finish_practice(panel)
    post(panel, first["token"] + "/answer", answer="yes")
    login(panel, db, "second")
    other = finish_practice(panel)
    assert first["token"] != other["token"]
    # when
    post(panel, other["token"] + "/answer", answer=second)
    # then
    result, = export_reviews(db)
    assert result["reading_correct"] == expected


def test_undo_reopens_only_the_latest_live_task(panel, db, course):
    # given
    record_clip(panel)
    login(panel, db)
    task = finish_practice(panel)
    post(panel, task["token"] + "/answer", answer="no")
    # when
    reopened = post(panel, task["token"] + "/undo").json()
    # then
    assert reopened["phase"] == "review" and reopened["token"] != task["token"]
    assert next(export_reviews(db))["no"] == 0


def test_v3_upgrade_preserves_community_votes_and_installs_qc(tmp_path):
    # given a minimal database with the v3 tables already present
    path = tmp_path / "v3.sqlite3"
    with closing(connect(path)) as db:
        db.executescript("""
            CREATE TABLE recordings (id TEXT PRIMARY KEY, prompt_id TEXT, status TEXT);
            INSERT INTO recordings VALUES ('r','p','approved');
            CREATE TABLE votes (recording_id TEXT, client_id TEXT, is_valid INTEGER, created_at TEXT);
            INSERT INTO votes VALUES ('r','voter',1,'today');
            PRAGMA user_version=3;
        """)
    # when
    init_db(path)
    # then
    with closing(connect(path)) as db:
        assert db.execute("SELECT is_valid FROM votes").fetchone()[0] == 1
        assert list(export_reviews(db))[0]["reading_correct"] == "pending"


def test_owner_form_embeds_audio_without_injecting_prompt_markup(panel, db, tmp_path):
    # given
    ids = [record_clip(panel) for _ in range(10)]
    db.execute("UPDATE recordings SET prompt_text=? WHERE id=?", ("</script><b>text", ids[0]))
    # when
    html = prepare_course(db, tmp_path / "var" / "audio", ids)
    # then
    assert html.count("data:audio/webm;base64,") == 10
    assert "</script><b>text" not in html


def test_missing_example_blocks_existing_live_assignment_until_retrained(panel, db, tmp_path, course):
    # given
    record_clip(panel)
    login(panel, db)
    task = finish_practice(panel)
    db.execute("DELETE FROM recordings WHERE id=?", (course[-1]["id"],))
    course[-1]["id"] = record_clip(panel)
    import_course(db, tmp_path / "var" / "audio", json.dumps(course))
    # when
    stale = post(panel, task["token"] + "/answer", answer="yes")
    # then
    assert stale.status_code == 409
    assert post(panel, "next").json()["phase"] == "practice"


def test_login_limits_failed_attempts(panel):
    # given the per-IP budget has been spent
    for _ in range(30):
        post(panel, "login", username="qc", password="x" * 257)
    # when
    response = post(panel, "login", username="qc", password="invalid")
    # then
    assert response.status_code == 429
