import pytest
from cryptography.fernet import Fernet

from dealercenter_agent.utils.crypto import decrypt_secret, encrypt_secret


def test_encrypt_then_decrypt_round_trips(monkeypatch):
    monkeypatch.setenv("INTEGRATION_CREDENTIAL_KEY", Fernet.generate_key().decode())
    ciphertext = encrypt_secret("hunter2")
    assert ciphertext != "hunter2"
    assert decrypt_secret(ciphertext) == "hunter2"


def test_missing_key_raises_immediately(monkeypatch, tmp_path):
    import dealercenter_agent.utils.crypto as crypto_module

    monkeypatch.delenv("INTEGRATION_CREDENTIAL_KEY", raising=False)
    # Neutralize the real .env's own key too — delenv only clears
    # os.environ, but CryptoConfig also reads _ENV_FILE directly.
    monkeypatch.setattr(crypto_module, "_ENV_FILE", tmp_path / "nonexistent.env")
    monkeypatch.setattr(crypto_module.CryptoConfig, "model_config", {"env_file": tmp_path / "nonexistent.env", "extra": "ignore"})
    with pytest.raises(ValueError, match="INTEGRATION_CREDENTIAL_KEY"):
        encrypt_secret("hunter2")
