from hermes_cortex.redactor import redact_text


def test_redacts_common_tokens_and_keys():
    raw = (
        "OpenAI sk-proj-abcdefghijklmnopqrstuvwxyz123456 "
        "Google AIzaSyDummyKeyValue1234567890abcdefghij "
        "NVIDIA nvapi-abcdefghijklmnopqrstuvwxyz123456 "
        "Telegram 123456789:AAH_abcdefghijklmnopqrstuvwxyz123456 "
        "Authorization: Bearer super_secret_token_value_123456 "
        "API_KEY=my_super_secret_password_value"
    )
    redacted, count = redact_text(raw)
    assert count >= 6
    assert "sk-proj-" not in redacted
    assert "AIzaSy" not in redacted
    assert "nvapi-" not in redacted
    assert "123456789:AAH" not in redacted
    assert "super_secret_token_value" not in redacted
    assert "my_super_secret_password_value" not in redacted


def test_preserves_env_var_placeholders_and_plain_text():
    raw = "Config uses API_KEY=${MY_SERVICE_API_KEY} and endpoint http://127.0.0.1:8080"
    redacted, count = redact_text(raw)
    assert count == 0
    assert redacted == raw
