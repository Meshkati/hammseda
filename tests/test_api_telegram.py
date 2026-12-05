"""The web app as the Telegram Mini App and the bot's webhook use it."""
import time

import pytest

from app.telegram import tg_client_id

from .support import (
    ID_KEY, OGG_AUDIO, TELEGRAM_SETTINGS, WEBHOOK_SECRET, db_bytes, make_init_data, next_clip,
    record_clip, telegram_headers, upload, vote,
)


@pytest.fixture
def client(make_client):
    with make_client(**TELEGRAM_SETTINGS) as c:
        yield c


@pytest.fixture
def disabled_client(make_client):
    with make_client(**{**TELEGRAM_SETTINGS, "tg_bot_token": ""}) as c:
        yield c


def record_as_telegram_user(client, user_id: int = 1001, **form) -> str:
    return record_clip(client, headers=telegram_headers(user_id), audio=OGG_AUDIO, **form)


def test_config_shows_the_bot_username_without_the_at_sign(client):
    # when
    config = client.get("/api/config").json()
    # then
    assert config["tg_bot_username"] == "hammseda_bot"


@pytest.mark.parametrize("key", ["", "too-short"])
def test_app_with_a_bot_token_refuses_to_start_without_a_long_hash_key(make_client, key):
    # when / then
    with pytest.raises(RuntimeError, match="HAMSEDA_ID_HASH_KEY"):
        make_client(**{**TELEGRAM_SETTINGS, "id_hash_key": key})


# ---------------------------------------------------------------- privacy

def test_telegram_user_id_is_not_written_to_disk(client, tmp_path):
    # when
    record_as_telegram_user(client, user_id=7770001234)
    # then
    assert b"7770001234" not in db_bytes(tmp_path / "var")


def test_email_sent_by_an_old_frontend_is_not_stored(client, tmp_path):
    # when: older cached frontends may still send the field
    record_as_telegram_user(client, email="Sara@Example.com")
    # then
    assert b"sara@example.com" not in db_bytes(tmp_path / "var").lower()


# --------------------------------------------------------------- identity

def test_telegram_upload_ignores_the_client_id_in_the_body(client):
    # given: a Telegram user uploads while claiming to be a browser
    rec_id = record_as_telegram_user(client, 1001, client_id="someone-elses-browser")
    # when
    response = next_clip(client, voter="someone-elses-browser")
    # then: the clip isn't that browser's, so it is offered to it
    assert response.json()["id"] == rec_id


def test_telegram_author_is_not_offered_their_own_clip(client):
    # given
    record_as_telegram_user(client, 1001)
    # when
    response = next_clip(client, headers=telegram_headers(1001))
    # then
    assert response.status_code == 404


def test_telegram_author_cannot_vote_on_their_own_clip(client):
    # given
    rec_id = record_as_telegram_user(client, 1001)
    # when
    response = vote(client, rec_id, headers=telegram_headers(1001))
    # then
    assert response.status_code == 403


def test_other_telegram_user_is_offered_the_clip(client):
    # given
    rec_id = record_as_telegram_user(client, 1001)
    # when
    response = next_clip(client, headers=telegram_headers(2002))
    # then
    assert response.json()["id"] == rec_id


def test_telegram_user_cannot_vote_twice_by_sending_a_new_client_id(client):
    # given
    rec_id = record_as_telegram_user(client, 1001)
    vote(client, rec_id, headers=telegram_headers(2002))
    # when
    response = vote(client, rec_id, "fresh-browser-id", headers=telegram_headers(2002))
    # then
    assert response.status_code == 409


@pytest.mark.parametrize("client_id", [
    pytest.param("tg-1001", id="raw-telegram-id"),
    pytest.param(tg_client_id(1001, ID_KEY), id="hashed-telegram-id"),
])
def test_browser_cannot_ask_for_clips_with_a_telegram_client_id(client, client_id):
    # when
    response = next_clip(client, voter=client_id)
    # then
    assert response.status_code == 400


@pytest.mark.parametrize("client_id", [
    pytest.param("tg-1001", id="raw-telegram-id"),
    pytest.param(tg_client_id(1001, ID_KEY), id="hashed-telegram-id"),
])
def test_browser_cannot_vote_with_a_telegram_client_id(client, client_id):
    # given
    rec_id = record_clip(client, client_id="author-browser-1")
    # when
    response = vote(client, rec_id, client_id)
    # then
    assert response.status_code == 400


@pytest.mark.parametrize("init_data", [
    pytest.param(lambda: make_init_data(token="1:other"), id="wrong-bot-token"),
    pytest.param(lambda: make_init_data(auth_date=int(time.time()) - 3 * 86400), id="expired"),
])
def test_invalid_init_data_is_unauthorized(client, init_data):
    # when
    response = next_clip(client, headers={"X-Telegram-Init-Data": init_data()})
    # then
    assert response.status_code == 401


# ---------------------------------------------------------- telegram off

def test_config_hides_the_bot_username_when_telegram_is_off(disabled_client):
    # when
    config = disabled_client.get("/api/config").json()
    # then
    assert config["tg_bot_username"] == ""


def test_init_data_is_refused_when_telegram_is_off(disabled_client):
    # when
    response = next_clip(disabled_client, headers=telegram_headers())
    # then
    assert response.status_code == 503


def test_webhook_is_not_found_when_telegram_is_off(disabled_client):
    # when
    response = disabled_client.post("/tg/webhook", json={},
                                    headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET})
    # then
    assert response.status_code == 404


# ----------------------------------------------------------------- webhook

START = {"update_id": 1, "message": {"message_id": 5, "text": "/start",
                                     "chat": {"id": 1001, "type": "private"}}}


@pytest.mark.parametrize("headers", [
    pytest.param({}, id="no-secret"),
    pytest.param({"X-Telegram-Bot-Api-Secret-Token": "wrong"}, id="wrong-secret"),
])
def test_webhook_without_the_right_secret_is_forbidden(client, headers):
    # when
    response = client.post("/tg/webhook", json=START, headers=headers)
    # then
    assert response.status_code == 403


def test_webhook_with_the_right_secret_answers_with_the_bot_reply(client):
    # when
    response = client.post("/tg/webhook", json=START,
                           headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET})
    # then
    assert response.json()["method"] == "sendMessage"


# -------------------------------------------------------------- rate limits

def test_telegram_account_at_its_upload_limit_is_refused(make_client):
    # given
    with make_client(**TELEGRAM_SETTINGS, uploads_per_hour=1) as client:
        record_as_telegram_user(client, 1001)
        # when
        response = upload(client, headers=telegram_headers(1001), client_id="")
    # then
    assert response.status_code == 429


def test_telegram_account_at_its_upload_limit_does_not_block_another_account(make_client):
    # given
    with make_client(**TELEGRAM_SETTINGS, uploads_per_hour=1) as client:
        record_as_telegram_user(client, 1001)
        # when
        response = upload(client, headers=telegram_headers(2002), client_id="")
    # then
    assert response.status_code == 201
