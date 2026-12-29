"""Réglages propres au CRM, lus dans l'environnement (.env)."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


STRICT_ENVS = {"prod", "production", "preprod", "pre-prod", "staging"}


def _runtime_dir() -> Path:
    return Path(__file__).resolve().parent.parent.parent


class CrmSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # "production" active les contrôles stricts (clé de chiffrement obligatoire, cookies Secure…)
    environment: str = Field(default="development", validation_alias=AliasChoices("CRM_ENV", "ENVIRONMENT"))
    cabinet_name: str = Field(default="Cabinet Belkhaan", validation_alias=AliasChoices("CRM_CABINET_NAME"))
    timezone: str = Field(default="Europe/Paris", validation_alias=AliasChoices("CRM_TIMEZONE"))

    # Clé Fernet (base64 urlsafe, 32 octets) pour chiffrer NIR, n° mutuelle, codes de porte, secrets TOTP.
    encryption_key: str = Field(default="", validation_alias=AliasChoices("CRM_ENCRYPTION_KEY"))
    # Sel secret pour les empreintes des codes de porte et OTP.
    hash_pepper: str = Field(default="", validation_alias=AliasChoices("CRM_HASH_PEPPER"))

    cookie_secure: bool = Field(default=True, validation_alias=AliasChoices("CRM_COOKIE_SECURE"))
    session_hours: int = Field(default=10, validation_alias=AliasChoices("CRM_SESSION_HOURS"))
    idle_minutes: int = Field(default=30, validation_alias=AliasChoices("CRM_IDLE_MINUTES"))

    data_dir: Path = Field(default_factory=lambda: _runtime_dir() / "data", validation_alias=AliasChoices("CRM_DATA_DIR"))
    max_upload_mb: int = Field(default=25, validation_alias=AliasChoices("CRM_MAX_UPLOAD_MB"))

    # Compte créé au premier démarrage (titulaire). Mot de passe à changer à la 1re connexion.
    bootstrap_email: str = Field(default="", validation_alias=AliasChoices("CRM_BOOTSTRAP_EMAIL"))
    bootstrap_password: str = Field(default="", validation_alias=AliasChoices("CRM_BOOTSTRAP_PASSWORD"))
    bootstrap_first_name: str = Field(default="Titulaire", validation_alias=AliasChoices("CRM_BOOTSTRAP_FIRST_NAME"))
    bootstrap_last_name: str = Field(default="Cabinet", validation_alias=AliasChoices("CRM_BOOTSTRAP_LAST_NAME"))

    # Porte : clé du boîtier passerelle (le serveur n'en garde qu'une empreinte).
    gate_device_key: str = Field(default="", validation_alias=AliasChoices("CRM_GATE_DEVICE_KEY"))
    code_lead_minutes: int = Field(default=30, validation_alias=AliasChoices("CRM_CODE_LEAD_MINUTES"))
    code_grace_minutes: int = Field(default=15, validation_alias=AliasChoices("CRM_CODE_GRACE_MINUTES"))

    # Facturation SESAM-Vitale : "sandbox" (simulation) tant que le contrat moteur agréé n'est pas signé.
    billing_engine: str = Field(default="sandbox", validation_alias=AliasChoices("CRM_BILLING_ENGINE"))
    billing_engine_url: str = Field(default="", validation_alias=AliasChoices("CRM_BILLING_ENGINE_URL"))
    billing_engine_key: str = Field(default="", validation_alias=AliasChoices("CRM_BILLING_ENGINE_KEY"))

    # Lien public de l'espace patient (envoyé dans les messages)
    portal_base_url: str = Field(default="https://admin.belkhaan-kine.fr/patient", validation_alias=AliasChoices("CRM_PORTAL_URL"))
    google_review_url: str = Field(default="", validation_alias=AliasChoices("CRM_GOOGLE_REVIEW_URL"))
    claude_model: str = Field(default="claude-sonnet-4-5", validation_alias=AliasChoices("CRM_CLAUDE_MODEL"))

    @property
    def is_production(self) -> bool:
        """Pré-prod et production ont exactement les mêmes protections (seules les données changent)."""
        return self.environment.lower() in STRICT_ENVS

    @property
    def upload_dir(self) -> Path:
        return Path(self.data_dir) / "uploads"


crm_settings = CrmSettings()
