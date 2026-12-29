from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_config_dir() -> Path:
    # runtime/app/settings.py -> runtime -> automation-core/config
    return Path(__file__).resolve().parent.parent.parent / "automation-core" / "config"


def _default_sqlite() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "cabinet.db"


class Settings(BaseSettings):
    # Tests / scripts : pour forcer des valeurs, utiliser
    #   Settings.model_validate({"D360_API_KEY": "...", "SQLITE_PATH": "...", ...})
    # (les kwargs Settings(d360_api_key=...) sont ignorés par pydantic-settings ici.)
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    d360_api_key: str = Field(default="", validation_alias=AliasChoices("D360_API_KEY", "D360-API-KEY"))
    d360_messages_url: str = Field(
        default="https://waba-v2.360dialog.io/messages",
        validation_alias=AliasChoices("D360_MESSAGES_URL"),
    )
    # Templates Meta (obligatoires hors fenêtre 24h). Vides = envoi texte session uniquement.
    d360_template_confirmation: str = Field(
        default="",
        validation_alias=AliasChoices("D360_TEMPLATE_CONFIRMATION"),
        description="Nom template Meta confirmation RDV (ex. confirmation_rdv). Params: date, heure.",
    )
    d360_template_cancellation: str = Field(
        default="",
        validation_alias=AliasChoices("D360_TEMPLATE_CANCELLATION"),
        description="Nom template Meta annulation RDV. Params: date, heure.",
    )
    d360_template_lang: str = Field(
        default="fr",
        validation_alias=AliasChoices("D360_TEMPLATE_LANG"),
    )
    anthropic_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "ANTHROPIC_KEY"),
    )
    config_dir: Path = Field(default_factory=_default_config_dir, validation_alias=AliasChoices("CONFIG_DIR"))
    sqlite_path: Path = Field(default_factory=_default_sqlite, validation_alias=AliasChoices("SQLITE_PATH"))
    webhook_secret: str = ""
    intent_classifier: str = Field(default="heuristic", description="heuristic | claude")
    auto_create_dossier: bool = Field(
        default=True,
        description="If true, unknown inbound numbers get a minimal dossier (sandbox). Set false in strict prod.",
    )
    host: str = "127.0.0.1"  # derrière nginx : jamais exposé directement sur Internet
    port: int = 8080

    @field_validator("config_dir", mode="before")
    @classmethod
    def _config_dir_no_empty_env(cls, v: object) -> object:
        """CONFIG_DIR= vide dans .env ne doit pas écraser le chemin vers automation-core/config."""
        if v is None:
            return _default_config_dir()
        if isinstance(v, str) and not v.strip():
            return _default_config_dir()
        return v

    @field_validator("sqlite_path", mode="before")
    @classmethod
    def _sqlite_path_no_empty_env(cls, v: object) -> object:
        if v is None:
            return _default_sqlite()
        if isinstance(v, str) and not v.strip():
            return _default_sqlite()
        return v

    brevo_api_key: str = Field(default="", validation_alias=AliasChoices("BREVO_API_KEY", "BREVO_KEY"))
    sms_fallback_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("SMS_FALLBACK_ENABLED"),
        description="Si true : SMS Brevo 35 min après rappel J1 si wa_j1_delivered=0 (sans webhook livraison, risque de doublons).",
    )
    sms_fallback_delay_minutes: int = Field(default=35, validation_alias=AliasChoices("SMS_FALLBACK_DELAY_MINUTES"))

    imap_host: str = Field(default="", validation_alias=AliasChoices("IMAP_HOST"))
    imap_user: str = Field(default="", validation_alias=AliasChoices("IMAP_USER", "IMAP_USERNAME"))
    imap_password: str = Field(default="", validation_alias=AliasChoices("IMAP_PASSWORD"))
    imap_folder: str = Field(default="INBOX", validation_alias=AliasChoices("IMAP_FOLDER"))
    imap_poll_limit: int = Field(default=20, validation_alias=AliasChoices("IMAP_POLL_LIMIT"))

    # Doctolib Pro (ouverture auto des fiches RDV pour récupérer le téléphone)
    doctolib_pro_email: str = Field(default="", validation_alias=AliasChoices("DOCTOLIB_PRO_EMAIL"))
    doctolib_pro_password: str = Field(default="", validation_alias=AliasChoices("DOCTOLIB_PRO_PASSWORD"))
    doctolib_profile_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "data" / "doctolib-profile",
        validation_alias=AliasChoices("DOCTOLIB_PROFILE_DIR"),
    )

    # Admin cabinet (https://admin.belkhaan-kine.fr)
    admin_password: str = Field(default="", validation_alias=AliasChoices("ADMIN_PASSWORD"))
    admin_password_hash: str = Field(default="", validation_alias=AliasChoices("ADMIN_PASSWORD_HASH"))
    admin_jwt_secret: str = Field(default="", validation_alias=AliasChoices("ADMIN_JWT_SECRET"))


settings = Settings()
