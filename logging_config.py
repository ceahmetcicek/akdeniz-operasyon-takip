# -*- coding: utf-8 -*-
"""Structured logging configuration for Freebuff Desktop v12."""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Any, Dict, Optional


_STD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


def _extras_of(record: logging.LogRecord) -> Dict[str, Any]:
    """LogRecord'a ``extra={...}`` ile eklenen alanlar (standart olmayanlar)."""
    return {k: v for k, v in record.__dict__.items() if k not in _STD_ATTRS and not k.startswith("_")}


class ExtraFormatter(logging.Formatter):
    """Düz metin biçimleyici: ``extra={...}`` alanlarını satırın sonuna ekler.

    Önceden ``logger.error("...", extra={"error": str(e)})`` çağrılarının hata ayrıntısı
    biçimde hiç yer almadığı için log dosyasında yalnız başlık görünüyordu.
    """

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        extras = _extras_of(record)
        if extras:
            text += " | " + " ".join(f"{k}={v}" for k, v in extras.items())
        return text


class JSONFormatter(logging.Formatter):
    """JSON log formatter for structured logging."""

    def format(self, record: logging.LogRecord) -> str:
        import json
        from datetime import datetime

        log_data = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        # Add extra fields if present
        if hasattr(record, "chat_id"):
            log_data["chat_id"] = record.chat_id
        if hasattr(record, "site_name"):
            log_data["site_name"] = record.site_name
        if hasattr(record, "outage_no"):
            log_data["outage_no"] = record.outage_no
        if hasattr(record, "duration_ms"):
            log_data["duration_ms"] = record.duration_ms

        for _k, _v in _extras_of(record).items():
            log_data.setdefault(_k, _v if isinstance(_v, (str, int, float, bool, type(None))) else str(_v))

        # Add exception info if present
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_data, ensure_ascii=False)


def setup_logging(
    level: int = logging.INFO,
    log_file: Optional[str] = None,
    json_format: bool = False,
    max_bytes: int = 10 * 1024 * 1024,  # 10 MB
    backup_count: int = 5,
) -> None:
    """
    Configure application-wide logging.

    Args:
        level: Minimum log level (default INFO)
        log_file: Optional path to log file (enables file handler with rotation)
        json_format: Use JSON formatter for file output (default False)
        max_bytes: Max size per log file before rotation
        backup_count: Number of rotated files to keep
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Clear existing handlers
    root_logger.handlers.clear()

    # Console handler with colored output
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)

    console_fmt = ExtraFormatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    console_handler.setFormatter(console_fmt)
    root_logger.addHandler(console_handler)

    # File handler with rotation (optional)
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        file_handler = logging.handlers.RotatingFileHandler(
            log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)

        if json_format:
            file_handler.setFormatter(JSONFormatter())
        else:
            file_fmt = ExtraFormatter(
                fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(funcName)s:%(lineno)d | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            file_handler.setFormatter(file_fmt)

        root_logger.addHandler(file_handler)

    # Suppress noisy third-party loggers
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)
    logging.getLogger("torch").setLevel(logging.WARNING)
    logging.getLogger("numba").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Get a logger instance for the given module name."""
    return logging.getLogger(name)



