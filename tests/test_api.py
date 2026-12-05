"""The web app as a browser uses it: pages, prompts, uploads, validation."""
import json
import re

import pytest

from .support import FAKE_WEBM, PROMPTS, next_clip, record_clip, stored, upload, vote


def next_prompt(client, **params):
    return client.get("/api/prompts/next", params=params)


# ------------------------------------------------------------------- pages

@pytest.mark.parametrize("path", ["/", "/validate", "/about", "/static/css/style.css"])
def test_page_is_served(client, path):
    # when
    response = client.get(path)
    # then
    assert response.status_code == 200


@pytest.mark.parametrize("path", ["/", "/validate", "/about"])
def test_page_link_preview_points_at_the_public_address(make_client, path):
    # given
    with make_client(public_url="https://example.org/") as client:
        # when
        html = client.get(path).text
    # then
    assert re.search(r'<meta property="og:image" content="https://example\.org/static/og\.png\?v=\w+">', html)
    assert "{{public_url}}" not in html


def test_link_preview_image_is_served_as_png(client):
    # when
    response = client.get("/static/og.png")
    # then
    assert response.headers["content-type"] == "image/png"


# ----------------------------------------------------------------- caching
# Pages are revalidated on every load; the files they name carry a hash of
# their content and are kept for a year. See app/assets.py.

def versioned_urls(text: str) -> dict[str, str]:
    """{"/static/js/record.js": "3f9a1c2b0d", ...} for every versioned address in text."""
    return dict(re.findall(r"(/static/[\w./-]+)\?v=(\w+)", text))


def test_page_names_its_scripts_and_styles_by_version(client):
    # when
    urls = versioned_urls(client.get("/").text)
    # then
    assert {"/static/css/style.css", "/static/js/record.js", "/static/js/common.js"} <= urls.keys()


def test_script_names_the_scripts_it_imports_by_version(client):
    # when
    urls = versioned_urls(client.get("/static/js/common.js").text)
    # then
    assert "/static/js/telegram.js" in urls


def test_page_is_revalidated_on_every_load(client):
    # when
    response = client.get("/")
    # then
    assert (response.headers["cache-control"], "etag" in response.headers) == ("no-cache", True)


def test_unchanged_page_is_answered_with_not_modified(client):
    # given
    etag = client.get("/").headers["etag"]
    # when
    response = client.get("/", headers={"If-None-Match": etag})
    # then
    assert response.status_code == 304


def test_file_at_its_current_version_is_kept_for_a_year(client):
    # given
    version = versioned_urls(client.get("/").text)["/static/js/record.js"]
    # when
    response = client.get(f"/static/js/record.js?v={version}")
    # then
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize("query", ["", "?v=old0000000"])
def test_file_without_its_current_version_is_kept_only_briefly(client, query):
    # when
    response = client.get(f"/static/js/record.js{query}")
    # then
    assert response.headers["cache-control"] == "public, max-age=300"


def test_binary_file_is_served_with_its_type(client):
    # when
    response = client.get("/static/fonts/Vazirmatn-Variable.woff2")
    # then
    assert (response.status_code, response.headers["content-type"]) == (200, "font/woff2")


@pytest.mark.parametrize("path", ["/", "/static/og.png"])
def test_page_and_preview_image_answer_head_requests(client, path):
    # when
    response = client.head(path)
    # then
    assert response.status_code == 200


def test_unknown_static_file_is_not_found(client):
    # when
    response = client.get("/static/js/missing.js")
    # then
    assert response.status_code == 404


def test_api_answers_are_not_stored(client):
    # when
    response = client.get("/api/stats")
    # then
    assert response.headers["cache-control"] == "no-store"


# ----------------------------------------------------------------- prompts
# Prompts with fewer recordings come first (see the first test). The filter
# tests below record a clip for the expected prompt first, so if the filter
# were ignored an unrecorded prompt would win every time, not just by chance.

def test_next_prompt_prefers_prompts_with_fewer_recordings(client):
    # given: every prompt but test-002 has a recording
    record_clip(client, prompt_id="test-001")
    record_clip(client, prompt_id="office-001")
    # when
    prompt = next_prompt(client).json()
    # then
    assert prompt["id"] == "test-002"


def test_next_prompt_has_the_requested_kind(client):
    # given: the only paragraph has a recording, the sentences have none
    record_clip(client, prompt_id="test-002")
    # when
    prompt = next_prompt(client, kind="paragraph").json()
    # then
    assert prompt["id"] == "test-002"


def test_next_prompt_skips_the_excluded_prompt(client):
    # given: test-002 has a recording, the excluded test-001 has none
    record_clip(client, prompt_id="test-002")
    # when
    prompt = next_prompt(client, track="tech", exclude="test-001").json()
    # then
    assert prompt["id"] == "test-002"


def test_excluded_prompt_is_repeated_when_no_other_prompt_matches(client):
    # given: test-001 is the only tech sentence
    # when
    prompt = next_prompt(client, track="tech", kind="sentence", exclude="test-001").json()
    # then
    assert prompt["id"] == "test-001"


def test_general_track_offers_only_general_prompts(client):
    # given: the only general prompt has a recording, the tech prompts have none
    record_clip(client, prompt_id="office-001")
    # when
    prompt = next_prompt(client, track="general").json()
    # then
    assert prompt["id"] == "office-001"


def test_tech_track_offers_no_general_prompts(client):
    # given: the only tech sentence has a recording, the general sentence has none
    record_clip(client, prompt_id="test-001")
    # when
    prompt = next_prompt(client, track="tech", kind="sentence").json()
    # then
    assert prompt["id"] == "test-001"


def test_unknown_track_is_rejected(client):
    # when
    response = next_prompt(client, track="nope")
    # then
    assert response.status_code == 422


def test_next_prompt_is_not_found_when_no_prompt_matches(client):
    # given: there is no long general prompt
    # when
    response = next_prompt(client, track="general", kind="long")
    # then
    assert response.status_code == 404


# ----------------------------------------------------------------- uploads

def test_valid_upload_is_accepted(client):
    # when
    response = upload(client)
    # then
    assert response.status_code == 201


def test_upload_without_consent_is_rejected(client):
    # when
    response = upload(client, consent="false")
    # then
    assert response.status_code == 400


def test_upload_asking_for_credit_without_a_name_is_rejected(client):
    # when
    response = upload(client, credit_opt_in="true", display_name="  ")
    # then
    assert response.status_code == 400


def test_upload_with_an_outdated_consent_version_is_rejected(client):
    # when
    response = upload(client, consent_version="old")
    # then
    assert response.status_code == 409


def test_upload_longer_than_the_maximum_duration_is_rejected(client):
    # given: the maximum is 420 s
    # when
    response = upload(client, duration_ms="421000")
    # then
    assert response.status_code == 400


def test_upload_whose_bytes_are_not_audio_is_rejected(client):
    # given
    not_audio = ("rec.webm", b"not really audio" * 200, "audio/webm")
    # when
    response = upload(client, audio=not_audio)
    # then
    assert response.status_code == 400


def test_upload_larger_than_the_maximum_size_is_rejected(make_client):
    # given: the maximum is 1 MB, and the file is just over it
    big = ("rec.webm", FAKE_WEBM + b"\x00" * (1024 * 1024), "audio/webm")
    with make_client(max_upload_mb=1) as client:
        # when
        response = upload(client, audio=big)
    # then
    assert response.status_code == 413


def test_request_declaring_a_body_far_over_the_maximum_is_refused_before_it_is_read(make_client):
    # given: the maximum is 1 MB and the request says 1 TB is coming
    with make_client(max_upload_mb=1) as client:
        # when
        response = client.post(
            "/api/recordings",
            content=b"",
            headers={"content-type": "multipart/form-data; boundary=x",
                     "content-length": str(1024 ** 4)},
        )
    # then
    assert response.status_code == 413


def test_body_sent_without_a_length_is_cut_off_once_it_passes_the_maximum(make_client):
    # given: the maximum is 1 MB and the body streams in without a Content-Length
    chunks_sent = 0

    def endless_body():
        nonlocal chunks_sent
        yield b"--x\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"a.webm\"\r\n"
        yield b"Content-Type: audio/webm\r\n\r\n"
        while chunks_sent < 100:  # 100 MB at most, so a broken limit can't hang the test
            chunks_sent += 1
            yield b"\x00" * (1024 * 1024)

    with make_client(max_upload_mb=1) as client:
        # when
        response = client.post(
            "/api/recordings",
            content=endless_body(),
            headers={"content-type": "multipart/form-data; boundary=x"},
        )
    # then
    assert response.status_code == 413


def test_upload_is_refused_when_the_disk_is_nearly_full(make_client):
    # given: more free space is required than any disk has
    with make_client(min_free_disk_mb=10**12) as client:
        # when
        response = upload(client)
    # then
    assert response.status_code == 507


def test_refused_upload_on_a_nearly_full_disk_stores_nothing(make_client, tmp_path):
    # given
    with make_client(min_free_disk_mb=10**12) as client:
        # when
        upload(client)
    # then
    assert not any(p.is_file() for p in (tmp_path / "var").rglob("*.webm"))


# ----------------------------------------------------------- channel labels
# Links are shared as /?ref=<channel>; the label travels with each upload.

def test_upload_keeps_the_channel_label_it_came_with(client, tmp_path):
    # when
    record_clip(client, ref="linkedin")
    # then
    assert stored(tmp_path / "var", "SELECT ref FROM recordings") == [("linkedin",)]


def test_channel_label_is_stored_in_lower_case(client, tmp_path):
    # when
    record_clip(client, ref="LinkedIn")
    # then
    assert stored(tmp_path / "var", "SELECT ref FROM recordings") == [("linkedin",)]


def test_upload_without_a_channel_label_has_none(client, tmp_path):
    # when
    record_clip(client)
    # then
    assert stored(tmp_path / "var", "SELECT ref FROM recordings") == [(None,)]


@pytest.mark.parametrize("label", [
    pytest.param("two words", id="space"),
    pytest.param("<script>", id="markup"),
    pytest.param("a" * 33, id="too-long"),
    pytest.param("-dash-first", id="leading-dash"),
    pytest.param("کانال", id="not-latin"),
])
def test_upload_with_an_unusable_channel_label_is_accepted_without_it(client, tmp_path, label):
    # when
    response = upload(client, ref=label)
    # then
    assert response.status_code == 201
    assert stored(tmp_path / "var", "SELECT ref FROM recordings") == [(None,)]


# ------------------------------------------------------------- rate limits
# The test client always calls from one address, like colleagues in an office.

def test_upload_beyond_the_contributor_limit_is_refused(make_client):
    # given
    with make_client(uploads_per_hour=2) as client:
        record_clip(client, client_id="sara-browser")
        record_clip(client, client_id="sara-browser")
        # when
        response = upload(client, client_id="sara-browser")
    # then
    assert response.status_code == 429


def test_contributor_at_their_limit_does_not_block_others_at_the_same_address(make_client):
    # given
    with make_client(uploads_per_hour=2) as client:
        record_clip(client, client_id="sara-browser")
        record_clip(client, client_id="sara-browser")
        # when
        response = upload(client, client_id="ali-browser")
    # then
    assert response.status_code == 201


def test_upload_beyond_the_address_limit_is_refused_for_a_new_contributor(make_client):
    # given
    with make_client(uploads_per_ip_per_hour=2) as client:
        record_clip(client, client_id="sara-browser")
        record_clip(client, client_id="ali-browser")
        # when
        response = upload(client, client_id="mina-browser")
    # then
    assert response.status_code == 429


def test_vote_beyond_the_address_limit_is_refused(make_client):
    # given
    with make_client(votes_per_hour=1) as client:
        first, second = record_clip(client), record_clip(client)
        vote(client, first, "voter-browser")
        # when
        response = vote(client, second, "voter-browser")
    # then
    assert response.status_code == 429


# -------------------------------------------------------------- validation

def test_author_is_not_offered_their_own_clip(client):
    # given
    record_clip(client, client_id="author-browser-1")
    # when
    response = next_clip(client, voter="author-browser-1")
    # then
    assert response.status_code == 404


def test_author_cannot_vote_on_their_own_clip(client):
    # given
    rec_id = record_clip(client, client_id="author-browser-1")
    # when
    response = vote(client, rec_id, voter="author-browser-1")
    # then
    assert response.status_code == 403


def test_other_browser_is_offered_the_clip_with_its_prompt_text(client):
    # given
    rec_id = record_clip(client, prompt_id="test-001")
    # when
    clip = next_clip(client, voter="voter-browser-1").json()
    # then
    assert (clip["id"], clip["text"]) == (rec_id, PROMPTS[0]["text"])


def test_clip_offered_for_validation_does_not_reveal_its_author(client):
    # given
    record_clip(client, client_id="author-browser-1", credit_opt_in="true", display_name="Sara")
    # when
    clip = next_clip(client, voter="voter-browser-1").json()
    # then
    assert not {"client_id", "display_name"} & set(clip)


def test_clip_audio_is_served_as_uploaded(client):
    # given
    record_clip(client)
    audio_url = next_clip(client, voter="voter-browser-1").json()["audio_url"]
    # when
    audio = client.get(audio_url)
    # then
    assert audio.content == FAKE_WEBM


def test_clip_of_a_text_that_is_no_longer_offered_can_still_be_validated(make_client, tmp_path):
    # given: a clip of test-002, then prompt files that no longer contain it
    with make_client() as client:
        rec_id = record_clip(client, prompt_id="test-002")
    remaining = tmp_path / "remaining-prompts"
    remaining.mkdir()
    (remaining / "test.jsonl").write_text(json.dumps(PROMPTS[0], ensure_ascii=False),
                                          encoding="utf-8")
    with make_client(prompts_dir=remaining) as client:
        # when
        clip = next_clip(client, voter="voter-browser-1").json()
    # then
    assert (clip["id"], clip["text"]) == (rec_id, PROMPTS[1]["text"])


def test_text_that_is_no_longer_in_the_prompt_files_is_not_offered(make_client, tmp_path):
    # given: prompt files that held three texts now hold only test-001
    with make_client():
        pass
    remaining = tmp_path / "remaining-prompts"
    remaining.mkdir()
    (remaining / "test.jsonl").write_text(json.dumps(PROMPTS[0], ensure_ascii=False),
                                          encoding="utf-8")
    with make_client(prompts_dir=remaining) as client:
        # when
        offered = {next_prompt(client).json()["id"] for _ in range(8)}
    # then
    assert offered == {"test-001"}


# ------------------------------------------------------------------ voting
# A clip is decided once one side has 2 votes and leads.

def test_one_upvote_keeps_the_clip_pending(client):
    # given
    rec_id = record_clip(client)
    # when
    response = vote(client, rec_id, voter="voter-browser-1")
    # then
    assert response.json()["status"] == "pending"


def test_two_upvotes_approve_the_clip(client):
    # given
    rec_id = record_clip(client)
    vote(client, rec_id, voter="voter-browser-1")
    # when
    response = vote(client, rec_id, voter="voter-browser-2")
    # then
    assert response.json()["status"] == "approved"


def test_two_downvotes_reject_the_clip(client):
    # given
    rec_id = record_clip(client)
    vote(client, rec_id, voter="voter-browser-1", is_valid=False)
    # when
    response = vote(client, rec_id, voter="voter-browser-2", is_valid=False)
    # then
    assert response.json()["status"] == "rejected"


def test_second_vote_from_the_same_browser_is_rejected(client):
    # given
    rec_id = record_clip(client)
    vote(client, rec_id, voter="voter-browser-1")
    # when
    response = vote(client, rec_id, voter="voter-browser-1")
    # then
    assert response.status_code == 409


def test_rejected_clip_audio_is_no_longer_served(client):
    # given
    rec_id = record_clip(client)
    vote(client, rec_id, voter="voter-browser-1", is_valid=False)
    vote(client, rec_id, voter="voter-browser-2", is_valid=False)
    # when
    response = client.get(f"/api/recordings/{rec_id}/audio")
    # then
    assert response.status_code == 404


# ------------------------------------------------------------------- stats

def test_approved_clip_is_counted_as_approved(client):
    # given
    rec_id = record_clip(client)
    vote(client, rec_id, voter="voter-browser-1")
    vote(client, rec_id, voter="voter-browser-2")
    # when
    stats = client.get("/api/stats").json()
    # then
    assert stats["approved_clips"] == 1


def test_rejected_clip_is_not_counted(client):
    # given
    rec_id = record_clip(client)
    vote(client, rec_id, voter="voter-browser-1", is_valid=False)
    vote(client, rec_id, voter="voter-browser-2", is_valid=False)
    # when
    stats = client.get("/api/stats").json()
    # then
    assert stats["clips"] == 0


def test_contributor_with_two_clips_is_counted_once(client):
    # given
    record_clip(client, client_id="author-browser-1", prompt_id="test-001")
    record_clip(client, client_id="author-browser-1", prompt_id="test-002")
    # when
    stats = client.get("/api/stats").json()
    # then
    assert stats["contributors"] == 1


# -------------------------------------------------------------------- goal
# The client's goals are one hour, then five hours, of recorded audio.

def approve(client, rec_id):
    vote(client, rec_id, voter="voter-browser-1")
    vote(client, rec_id, voter="voter-browser-2")


def test_goal_is_the_first_one_before_any_recording(client):
    # when
    goal = client.get("/api/stats").json()["goal"]
    # then
    assert (goal["number"], goal["of"], goal["hours"], goal["reached"]) == (1, 2, 1, False)


def test_goal_counts_audio_awaiting_votes(client):
    # given: three minutes of audio nobody has voted on
    record_clip(client, duration_ms="180000")
    # when
    goal = client.get("/api/stats").json()["goal"]
    # then
    assert goal["recorded_minutes"] == 3


def test_goal_counts_approved_audio(client):
    # given: three minutes of audio, approved
    approve(client, record_clip(client, duration_ms="180000"))
    # when
    goal = client.get("/api/stats").json()["goal"]
    # then
    assert goal["recorded_minutes"] == 3


def test_goal_does_not_count_rejected_audio(client):
    # given: three minutes of audio, rejected
    rec_id = record_clip(client, duration_ms="180000")
    vote(client, rec_id, voter="voter-browser-1", is_valid=False)
    vote(client, rec_id, voter="voter-browser-2", is_valid=False)
    # when
    goal = client.get("/api/stats").json()["goal"]
    # then
    assert goal["recorded_minutes"] == 0


def test_goal_reports_approved_and_pending_audio_separately(client):
    # given: two minutes approved, three minutes waiting for votes
    approve(client, record_clip(client, duration_ms="120000"))
    record_clip(client, duration_ms="180000")
    # when
    goal = client.get("/api/stats").json()["goal"]
    # then
    assert (goal["approved_minutes"], goal["pending_minutes"]) == (2, 3)


def test_goal_is_reached_by_audio_awaiting_votes(make_client):
    # given: the first goal is three minutes, and three minutes wait for votes
    with make_client(goal_hours=(0.05, 5.0)) as client:
        record_clip(client, duration_ms="180000")
        # when
        goal = client.get("/api/stats").json()["goal"]
    # then
    assert (goal["number"], goal["hours"]) == (2, 5)


def test_next_goal_is_shown_once_the_first_is_reached(make_client):
    # given: the first goal is three minutes, and three minutes are approved
    with make_client(goal_hours=(0.05, 5.0)) as client:
        approve(client, record_clip(client, duration_ms="180000"))
        # when
        goal = client.get("/api/stats").json()["goal"]
    # then
    assert (goal["number"], goal["hours"], goal["reached"]) == (2, 5, False)


def test_last_goal_stays_and_is_marked_reached(make_client):
    # given
    with make_client(goal_hours=(0.05,)) as client:
        approve(client, record_clip(client, duration_ms="180000"))
        # when
        goal = client.get("/api/stats").json()["goal"]
    # then
    assert (goal["number"], goal["reached"]) == (1, True)


def test_there_is_no_goal_when_none_is_configured(make_client):
    # given
    with make_client(goal_hours=()) as client:
        # when
        goal = client.get("/api/stats").json()["goal"]
    # then
    assert goal is None
