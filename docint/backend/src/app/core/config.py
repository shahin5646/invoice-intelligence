"""The only module that reads the environment."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    worker_slots: int = 2
    llm_provider: str = ""          # TBD: owner? Blank until the model bake-off picks one
    llm_model: str = ""
    auto_approve: bool = False      # stays False until the gate in docs/architecture.md 15.1
    max_file_mb: int = 10
    max_pages: int = 5
    max_pixels: int = 25_000_000
    storage_root: str = "./data/objects"
    s3_endpoint_url: str = ""
    s3_public_endpoint_url: str = ""
    s3_bucket: str = "docint"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    auth_secret: str = ""
    auth_username: str = ""
    auth_password: str = ""
    auth_tenant_id: str = ""
    auth_role: str = "admin"
    auth_token_ttl_s: int = 86400
    allowed_origins: tuple[str, ...] = ("http://localhost:5173",)
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""
    inbound_webhook_secret: str = ""
    tally_url: str = "http://localhost:9000"
    tally_company: str = ""
    tally_timeout_seconds: float = 15.0
    environment: str = "development"
    ocr_mode: str = "auto"
    ocr_lang: str = "en"
    allow_remote_llm_on_real_data: bool = False
    llm_allowed_hosts: tuple[str, ...] = ()
    tally_allowed_hosts: tuple[str, ...] = ()
    retention_days: int = 30
    abandoned_upload_hours: int = 24
    rate_limit_per_minute: int = 60
    global_daily_doc_cap: int = 1000
    daily_llm_spend_cap_usd: float = 0.0
    antivirus_mode: str = "basic"
    clamd_host: str = "clamd"
    clamd_port: int = 3310
    alert_webhook_url: str = ""
    alert_allowed_hosts: tuple[str, ...] = ()
    bulk_approve_enabled: bool = False
    max_files_per_batch: int = 50

    def __post_init__(self) -> None:
        if self.llm_provider.strip().lower() == "fake" and self.environment.strip().lower() != "demo":
            raise RuntimeError("LLM_PROVIDER=fake is only allowed when ENVIRONMENT=demo")


def load() -> Settings:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set (see backend/.env.example)")
    return Settings(
        database_url=url,
        worker_slots=int(os.environ.get("WORKER_SLOTS", "2")),
        llm_provider=os.environ.get("LLM_PROVIDER", ""),
        llm_model=os.environ.get("LLM_MODEL", ""),
        max_file_mb=int(os.environ.get("MAX_FILE_MB", "10")),
        max_pages=int(os.environ.get("MAX_PAGES", "5")),
        max_pixels=int(os.environ.get("MAX_PIXELS", "25000000")),
        storage_root=os.environ.get("STORAGE_ROOT", "./data/objects"),
        s3_endpoint_url=os.environ.get("S3_ENDPOINT_URL", ""),
        s3_public_endpoint_url=os.environ.get("S3_PUBLIC_ENDPOINT_URL", ""),
        s3_bucket=os.environ.get("S3_BUCKET", "docint"),
        s3_access_key=os.environ.get("S3_ACCESS_KEY", ""),
        s3_secret_key=os.environ.get("S3_SECRET_KEY", ""),
        s3_region=os.environ.get("S3_REGION", "us-east-1"),
        auth_secret=os.environ.get("AUTH_SECRET", ""),
        auth_username=os.environ.get("AUTH_USERNAME", ""),
        auth_password=os.environ.get("AUTH_PASSWORD", ""),
        auth_tenant_id=os.environ.get("AUTH_TENANT_ID", ""),
        auth_role=os.environ.get("AUTH_ROLE", "admin"),
        auth_token_ttl_s=int(os.environ.get("AUTH_TOKEN_TTL_S", "86400")),
        allowed_origins=tuple(
            o.strip()
            for o in os.environ.get("ALLOWED_ORIGINS", "http://localhost:5173").split(",")
            if o.strip()
        ),
        langfuse_public_key=os.environ.get("LANGFUSE_PUBLIC_KEY", ""),
        langfuse_secret_key=os.environ.get("LANGFUSE_SECRET_KEY", ""),
        langfuse_host=os.environ.get("LANGFUSE_HOST", ""),
        inbound_webhook_secret=os.environ.get("INBOUND_WEBHOOK_SECRET", ""),
        tally_url=os.environ.get("TALLY_URL", "http://localhost:9000"),
        tally_company=os.environ.get("TALLY_COMPANY", ""),
        tally_timeout_seconds=float(os.environ.get("TALLY_TIMEOUT_SECONDS", "15.0")),
        environment=os.environ.get("ENVIRONMENT", "development"),
        ocr_mode=os.environ.get("OCR_MODE", "auto"),
        ocr_lang=os.environ.get("OCR_LANG", "en"),
        allow_remote_llm_on_real_data=(
            os.environ.get("ALLOW_REMOTE_LLM_ON_REAL_DATA", "false").strip().lower()
            in {"1", "true", "yes"}
        ),
        llm_allowed_hosts=tuple(
            h.strip().lower()
            for h in os.environ.get("LLM_ALLOWED_HOSTS", "").split(",")
            if h.strip()
        ),
        tally_allowed_hosts=tuple(
            h.strip().lower()
            for h in os.environ.get("TALLY_ALLOWED_HOSTS", "").split(",")
            if h.strip()
        ),
        retention_days=int(os.environ.get("RETENTION_DAYS", "30")),
        abandoned_upload_hours=int(os.environ.get("ABANDONED_UPLOAD_HOURS", "24")),
        rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60")),
        global_daily_doc_cap=int(os.environ.get("GLOBAL_DAILY_DOC_CAP", "1000")),
        daily_llm_spend_cap_usd=float(os.environ.get("DAILY_LLM_SPEND_CAP_USD", "0.0")),
        antivirus_mode=os.environ.get("ANTIVIRUS_MODE", "basic").strip().lower(),
        clamd_host=os.environ.get("CLAMD_HOST", "clamd").strip(),
        clamd_port=int(os.environ.get("CLAMD_PORT", "3310")),
        alert_webhook_url=os.environ.get("ALERT_WEBHOOK_URL", "").strip(),
        alert_allowed_hosts=tuple(
            h.strip().lower()
            for h in os.environ.get("ALERT_ALLOWED_HOSTS", "").split(",")
            if h.strip()
        ),
        bulk_approve_enabled=(
            os.environ.get("BULK_APPROVE_ENABLED", "false").strip().lower()
            in {"1", "true", "yes"}
        ),
        max_files_per_batch=max(1, int(os.environ.get("MAX_FILES_PER_BATCH", "50"))),
    )
