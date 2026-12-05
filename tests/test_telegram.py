import pytest

from app.telegram import (
    InvalidInitData, TelegramUser, tg_client_id, verify_init_data, webhook_reply,
)

from .support import BOT_TOKEN, ID_KEY, make_init_data

AUTH_DATE = 1_767_225_600
MAX_AGE_S = 3600


# ------------------------------------------------------------ initData check

def test_valid_init_data_returns_the_user():
    # given
    init_data = make_init_data(1001, auth_date=AUTH_DATE)
    # when
    user = verify_init_data(init_data, BOT_TOKEN, MAX_AGE_S, now=AUTH_DATE + 60)
    # then
    assert user == TelegramUser(id=1001, first_name="سارا", last_name="Rahimi", username="sara")


@pytest.mark.parametrize("sign_signature", [
    pytest.param(True, id="signature-field-signed"),
    pytest.param(False, id="signature-field-not-signed"),
])
def test_init_data_with_a_signature_field_is_accepted(sign_signature):
    # given
    init_data = make_init_data(1001, auth_date=AUTH_DATE, signature="ed25519sig",
                               sign_signature=sign_signature)
    # when
    user = verify_init_data(init_data, BOT_TOKEN, MAX_AGE_S, now=AUTH_DATE + 60)
    # then
    assert user.id == 1001


def test_init_data_signed_with_another_bot_token_is_rejected():
    # given
    init_data = make_init_data(1001, token="999:other-token", auth_date=AUTH_DATE)
    # when / then
    with pytest.raises(InvalidInitData):
        verify_init_data(init_data, BOT_TOKEN, MAX_AGE_S, now=AUTH_DATE + 60)


def test_init_data_with_a_tampered_user_id_is_rejected():
    # given
    init_data = make_init_data(1001, auth_date=AUTH_DATE).replace("1001", "1002")
    # when / then
    with pytest.raises(InvalidInitData):
        verify_init_data(init_data, BOT_TOKEN, MAX_AGE_S, now=AUTH_DATE + 60)


def test_init_data_older_than_the_max_age_is_rejected():
    # given
    init_data = make_init_data(1001, auth_date=AUTH_DATE)
    # when / then
    with pytest.raises(InvalidInitData):
        verify_init_data(init_data, BOT_TOKEN, MAX_AGE_S, now=AUTH_DATE + MAX_AGE_S + 1)


@pytest.mark.parametrize("junk", [
    pytest.param("", id="empty"),
    pytest.param("hash=abc", id="hash-only"),
    pytest.param("not a query string", id="not-a-query-string"),
    pytest.param("user=1&auth_date=1", id="unsigned"),
])
def test_malformed_init_data_is_rejected(junk):
    # when / then
    with pytest.raises(InvalidInitData):
        verify_init_data(junk, BOT_TOKEN, MAX_AGE_S, now=AUTH_DATE)


# --------------------------------------------------------------- client id

def test_telegram_client_id_does_not_contain_the_user_id():
    # when
    client_id = tg_client_id(7770001234, ID_KEY)
    # then
    assert "7770001234" not in client_id


def test_telegram_client_id_is_the_same_for_int_and_str_user_ids():
    # when
    from_int, from_str = tg_client_id(1001, ID_KEY), tg_client_id("1001", ID_KEY)
    # then
    assert from_int == from_str


def test_telegram_client_ids_of_different_users_differ():
    # when
    first, second = tg_client_id(1001, ID_KEY), tg_client_id(1002, ID_KEY)
    # then
    assert first != second


def test_telegram_client_id_changes_with_the_hash_key():
    # when
    first, second = tg_client_id(1001, ID_KEY), tg_client_id(1001, "another-key-for-tests")
    # then
    assert first != second


# ----------------------------------------------------------- webhook reply

PUBLIC_URL = "https://hammseda.ir"


def message_update(chat_type: str = "private", **message) -> dict:
    return {"update_id": 1, "message": {"message_id": 5, "chat": {"id": 1001, "type": chat_type},
                                        **message}}


def test_start_in_a_private_chat_sends_a_message_to_that_chat():
    # when
    reply = webhook_reply(message_update(text="/start"), PUBLIC_URL)
    # then
    assert (reply["method"], reply["chat_id"]) == ("sendMessage", 1001)


def test_start_reply_has_buttons_that_open_the_record_and_validate_pages():
    # when
    reply = webhook_reply(message_update(text="/start"), PUBLIC_URL)
    # then
    urls = [row[0]["web_app"]["url"] for row in reply["reply_markup"]["inline_keyboard"]]
    assert urls == ["https://hammseda.ir/", "https://hammseda.ir/validate"]


def test_start_with_a_channel_label_passes_it_on_to_both_pages():
    # when: the bot was opened from t.me/hammseda_bot?start=linkedin
    reply = webhook_reply(message_update(text="/start linkedin"), PUBLIC_URL)
    # then
    urls = [row[0]["web_app"]["url"] for row in reply["reply_markup"]["inline_keyboard"]]
    assert urls == ["https://hammseda.ir/?ref=linkedin", "https://hammseda.ir/validate?ref=linkedin"]


def test_start_with_an_unusable_channel_label_opens_the_plain_pages():
    # when
    reply = webhook_reply(message_update(text="/start a&b=c"), PUBLIC_URL)
    # then
    urls = [row[0]["web_app"]["url"] for row in reply["reply_markup"]["inline_keyboard"]]
    assert urls == ["https://hammseda.ir/", "https://hammseda.ir/validate"]


def test_message_in_a_group_is_ignored():
    # when
    reply = webhook_reply(message_update("group", text="/start"), PUBLIC_URL)
    # then
    assert reply == {}


def test_message_without_text_is_ignored():
    # when
    reply = webhook_reply(message_update(photo=[{"file_id": "x"}]), PUBLIC_URL)
    # then
    assert reply == {}
