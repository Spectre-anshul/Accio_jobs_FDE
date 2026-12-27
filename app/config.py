"""Environment settings. Reads a local .env if present (never committed)."""
from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


class Settings:
    def __init__(self) -> None:
        self.tms_base_url = os.getenv("TMS_BASE_URL", "").rstrip("/")
        self.tms_api_key = os.getenv("TMS_API_KEY", "")
        self.tms_auth_header = os.getenv("TMS_AUTH_HEADER", "Authorization")
        self.tms_auth_scheme = os.getenv("TMS_AUTH_SCHEME", "Bearer")
        self.tms_rate_limit = int(os.getenv("TMS_RATE_LIMIT", "28"))
        self.eval_api_enabled = _bool("EVAL_API_ENABLED")
        self.aws_region = os.getenv("AWS_REGION", "us-east-1")
        self.bedrock_model_id = os.getenv("BEDROCK_MODEL_ID", "")
        self.console_password = os.getenv("CONSOLE_PASSWORD", "")
        self.reminder_after_minutes = _float("REMINDER_AFTER_MINUTES", "60")
        self.no_reply_handoff_minutes = _float("NO_REPLY_HANDOFF_MINUTES", "120")
        # USD per million tokens
        self.llm_input_price = _float("LLM_INPUT_PRICE", "0.06")
        self.llm_output_price = _float("LLM_OUTPUT_PRICE", "0.24")
        self.usd_inr = _float("USD_INR", "85")
        self.voice_enabled = _bool("VOICE_ENABLED")
        self.db_path = os.getenv("DB_PATH", "data/ndr.db")
        self.poll_enabled = _bool("POLL_ENABLED", "true")
        self.poll_interval_seconds = _float("POLL_INTERVAL_SECONDS", "300")
        self.public_base_url = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
        self.secret = os.getenv("APP_SECRET", "") or (self.console_password + "-ndr-rescue")
        self.ops_contact = os.getenv("OPS_CONTACT", "support@dellivery.example")


settings = Settings()
