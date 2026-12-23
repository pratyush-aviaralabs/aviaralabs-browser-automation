"""Fernet-based encryption for secrets that must be decryptable later
(integration credentials, webhook signing secrets) — unlike
WebhookApiKey's one-way hash, these need to come back out in plaintext
to actually use (fill a login form, compute an HMAC signature)."""

from pathlib import Path

from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class CryptoConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    integration_credential_key: str


def _get_fernet() -> Fernet:
    try:
        cfg = CryptoConfig()
    except Exception as exc:  # noqa: BLE001 - re-raised below with a clear, specific message
        raise ValueError(
            "INTEGRATION_CREDENTIAL_KEY is not set — generate one with "
            "Fernet.generate_key() and add it to .env"
        ) from exc
    return Fernet(cfg.integration_credential_key.encode())


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str) -> str:
    return _get_fernet().decrypt(ciphertext.encode()).decode()
