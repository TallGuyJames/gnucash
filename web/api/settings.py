"""Settings, read from the environment once at startup. Bad settings stop the server."""

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_UI = Path(__file__).resolve().parent.parent / "ui" / "dist"
INSTALLED = Path(__file__).resolve().parents[2] / "RELEASE"  # Only a packed release has this file.
TEAM_SUFFIX = ".cloudflareaccess.com"
# From web/deploy/gncweb.env.example. Taken as they are, these would let in the wrong people.
EXAMPLES = {"cf_team": "example", "cf_aud": "replace-with-the-application-audience-tag", "admin_email": "admin@example.com"}


class SettingsError(Exception):
    pass


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def clean_email(value: str) -> str:
    """Lower-case an email. ASCII only: some other letters lower-case into ASCII ones,
    which would let one address stand in for another."""
    value = value.strip()
    if not (value.isascii() and value.isprintable()) or len(value) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+", value):
        raise ValueError("Enter a valid email address.")
    return value.lower()


@dataclass(frozen=True)
class Settings:
    book: Path
    data: Path
    cf_team: str = ""
    cf_aud: str = ""
    admin_email: str = ""
    dev_user: str = ""
    bind: str = "127.0.0.1"
    port: int = 8000
    origin: str = ""
    name: str = "GnuCash"
    accent: str = ""
    ui: Path = DEFAULT_UI
    max_json: int = 1024 * 1024
    max_upload: int = 20 * 1024 * 1024
    import_memory: int = 1024  # MB
    timeout: float = 30.0
    start_timeout: float = 120.0
    # "module:function" run in the worker process. Not read from the environment.
    worker: str = "web.engine.worker:main"

    def __post_init__(self):
        for name in ("admin_email", "dev_user"):
            value = getattr(self, name)
            if value:
                try:
                    object.__setattr__(self, name, clean_email(value))
                except ValueError as exc:
                    raise SettingsError(f"GNCWEB_{name.upper()}: {exc}") from None
        if self.dev_user:
            if not is_loopback(self.bind):
                raise SettingsError("GNCWEB_DEV_USER is only allowed when GNCWEB_BIND is 127.0.0.1.")
            if self.cf_team or self.cf_aud:
                raise SettingsError("Set either GNCWEB_DEV_USER or the GNCWEB_CF_ settings, not both.")
        elif not (self.cf_team and self.cf_aud):
            raise SettingsError("GNCWEB_CF_TEAM and GNCWEB_CF_AUD are both required.")
        else:
            team = self.cf_team.lower().removesuffix(TEAM_SUFFIX)
            if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", team):
                raise SettingsError("GNCWEB_CF_TEAM must be the team name on its own.")
            object.__setattr__(self, "cf_team", team)
        if self.origin and not re.fullmatch(r"https?://[^/\s]+", self.origin):
            raise SettingsError("GNCWEB_ORIGIN must look like https://books.example.com.")

        if self.import_memory < 256:
            raise SettingsError("GNCWEB_IMPORT_MEMORY must be 256 or more.")
        if self.accent and not re.fullmatch(r"#[0-9a-fA-F]{6}", self.accent):
            raise SettingsError("GNCWEB_ACCENT must be a color like #1a7f5a.")

    @property
    def trial(self) -> Path:
        """While this file exists, a new release is being tried and nothing may be changed."""
        return self.data / "on-trial"

    @property
    def issuer(self) -> str:
        return f"https://{self.cf_team}{TEAM_SUFFIX}"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        def need(name: str) -> str:
            if not env.get(name):
                raise SettingsError(f"{name} is required.")
            return env[name]

        def number(name: str, default, kind):
            try:
                value = kind(env.get(name) or default)
            except ValueError:
                raise SettingsError(f"{name} must be a number.") from None
            if not 0 < value < 1e12:
                raise SettingsError(f"{name} must be more than zero.")
            return value

        settings = cls(
            book=Path(need("GNCWEB_BOOK")),
            data=Path(need("GNCWEB_DATA")),
            cf_team=env.get("GNCWEB_CF_TEAM", ""),
            cf_aud=env.get("GNCWEB_CF_AUD", ""),
            admin_email=env.get("GNCWEB_ADMIN_EMAIL", ""),
            dev_user=env.get("GNCWEB_DEV_USER", ""),
            bind=env.get("GNCWEB_BIND") or cls.bind,
            port=number("GNCWEB_PORT", cls.port, int),
            origin=env.get("GNCWEB_ORIGIN", "").rstrip("/").lower(),
            name=env.get("GNCWEB_NAME", "").strip() or cls.name,
            accent=env.get("GNCWEB_ACCENT", "").strip(),
            ui=Path(env.get("GNCWEB_UI") or DEFAULT_UI),
            max_json=number("GNCWEB_MAX_JSON", cls.max_json, int),
            max_upload=number("GNCWEB_MAX_UPLOAD", cls.max_upload, int),
            import_memory=number("GNCWEB_IMPORT_MEMORY", cls.import_memory, int),
            timeout=number("GNCWEB_TIMEOUT", cls.timeout, float),
            start_timeout=number("GNCWEB_START_TIMEOUT", cls.start_timeout, float),
        )
        if settings.dev_user and INSTALLED.exists() and env.get("GNCWEB_REHEARSAL") != "1":
            raise SettingsError("GNCWEB_DEV_USER lets people in without signing in, so an installed server refuses it.")
        for name, example in EXAMPLES.items():
            if getattr(settings, name) == example:
                raise SettingsError(f"GNCWEB_{name.upper()} still holds the example value.")
        return settings
