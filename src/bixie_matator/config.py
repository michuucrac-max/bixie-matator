"""Environment configuration with safe command-registration defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


_TRUE_VALUES = {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    token: str
    app_id: str | None
    test_server_id: str | None
    allow_global_commands: bool
    log_level: str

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

        return cls(
            token=token,
            app_id=app_id,
            test_server_id=test_server_id,
            allow_global_commands=allow_global_commands,
            log_level=log_level,
        )
