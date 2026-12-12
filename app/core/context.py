"""Application context shared by routes and services."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import sessionmaker

from app.core.clock import Clock
from app.core.config import Settings
from app.services.voice.base import VoiceProvider


class SheetsGateway(Protocol):
    backend_name: str

    def read_technicians(self) -> list[dict[str, str]]: ...

    def upsert_result(self, technician_id: str, fields: dict[str, str]) -> None: ...

    def ensure_headers(self) -> None: ...

    def snapshot(self) -> list[dict[str, str]]: ...


@dataclass
class AppContext:
    settings: Settings
    session_factory: sessionmaker
    sheets: SheetsGateway
    voice: VoiceProvider
    clock: Clock
