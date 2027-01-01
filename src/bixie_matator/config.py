"""Environment configuration with safe command-registration defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from .presence import DEFAULT_ROTATING_STATUSES, LEGACY_DEFAULT_ROTATING_STATUSES


_TRUE_VALUES = {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    token: str
    app_id: str | None
    test_server_id: str | None
    allow_global_commands: bool
    log_level: str
    rotating_statuses: tuple[str, ...]
    status_rotation_interval: int
    profile_banner_url: str | None = None
    dashboard_oauth_client_id: str | None = None
    dashboard_oauth_client_secret: str | None = None
    dashboard_base_url: str | None = None
    dashboard_host: str = "0.0.0.0"
    dashboard_port: int = 10000

    @property
    def dashboard_enabled(self) -> bool:
        return bool(self.dashboard_oauth_client_id and self.dashboard_base_url)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env

        token = source.get("MATADOR_TOKEN", "").strip()
        if not token:
            raise ValueError("MATADOR_TOKEN is required.")

        app_id = source.get("MATADOR_APP_ID", "").strip() or None
        test_server_id = source.get("MATADOR_TEST_SERVER_ID", "").strip() or None
        allow_global_commands = (
            source.get("MATADOR_ALLOW_GLOBAL_COMMANDS", "").strip().lower()
            in _TRUE_VALUES
        )

        # The Matador SDK replaces the app's complete command list on startup.
        # Never allow accidental global registration during development.
        if not test_server_id and not allow_global_commands:
            raise ValueError(
                "MATADOR_TEST_SERVER_ID is required. "
                "Set MATADOR_ALLOW_GLOBAL_COMMANDS=true only when the "
                "complete production command catalogue is ready."
            )

        log_level = source.get("MATADOR_LOG_LEVEL", "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            log_level = "INFO"

        raw_statuses = source.get("MATATOR_ROTATING_STATUSES")
        migrated_legacy_statuses = False
        if raw_statuses is None or not raw_statuses.strip():
            rotating_statuses = DEFAULT_ROTATING_STATUSES
        elif raw_statuses.strip().casefold() in {"off", "false", "0", "disabled"}:
            rotating_statuses = ()
        else:
            parsed_statuses = tuple(dict.fromkeys(
                item.strip()[:100]
                for item in raw_statuses.split("|")
                if item.strip()
            ))
            if parsed_statuses == LEGACY_DEFAULT_ROTATING_STATUSES:
                rotating_statuses = DEFAULT_ROTATING_STATUSES
                migrated_legacy_statuses = True
            else:
                rotating_statuses = parsed_statuses

        raw_interval = source.get("MATATOR_STATUS_INTERVAL", "30")
        try:
            status_rotation_interval = int(raw_interval)
        except (TypeError, ValueError):
            status_rotation_interval = 30
        if migrated_legacy_statuses and str(raw_interval).strip() == "60":
            status_rotation_interval = 30
        status_rotation_interval = max(15, min(3600, status_rotation_interval))

        profile_banner_url = source.get("BIXIE_MATATOR_PROFILE_BANNER_URL", "").strip() or None
        dashboard_base_url = source.get("MATATOR_DASHBOARD_URL", "").strip().rstrip("/") or None
        dashboard_oauth_client_id = (
            source.get("MATATOR_DASHBOARD_OAUTH_CLIENT_ID", "").strip()
            or app_id
        ) or None
        dashboard_oauth_client_secret = source.get("MATATOR_DASHBOARD_OAUTH_CLIENT_SECRET", "").strip() or None
        dashboard_host = source.get("MATATOR_DASHBOARD_HOST", "0.0.0.0").strip() or "0.0.0.0"
        try:
            dashboard_port = int(source.get("MATATOR_DASHBOARD_PORT", source.get("PORT", "10000")))
        except (TypeError, ValueError):
            dashboard_port = 10000
        if not 1 <= dashboard_port <= 65535:
            dashboard_port = 10000

        return cls(
            token=token,
            app_id=app_id,
            test_server_id=test_server_id,
            allow_global_commands=allow_global_commands,
            log_level=log_level,
            rotating_statuses=rotating_statuses,
            status_rotation_interval=status_rotation_interval,
            profile_banner_url=profile_banner_url,
            dashboard_oauth_client_id=dashboard_oauth_client_id,
            dashboard_oauth_client_secret=dashboard_oauth_client_secret,
            dashboard_base_url=dashboard_base_url,
            dashboard_host=dashboard_host,
            dashboard_port=dashboard_port,
        )
