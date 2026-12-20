import os
from datetime import date

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data", "ps2_mock_company", "ps2_mock_company")
DB_DIR = os.path.join(BASE_DIR, "database")
DB_PATH = os.path.join(DB_DIR, "database.db")
BACKUP_DIR = os.path.join(DB_DIR, "backups")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
MOCK_TOOLS_LOG = os.path.join(DATA_DIR, "tools", "tools_log.jsonl")


class Config:
    SECRET_KEY = os.environ.get("MERIDIAN_SECRET_KEY", "meridian-procureai-offline-2026-secret-key-change-in-prod")
    DATABASE_PATH = DB_PATH
    DATA_DIR = DATA_DIR
    UPLOAD_FOLDER = UPLOAD_DIR
    BACKUP_FOLDER = BACKUP_DIR
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB upload limit
    ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "doc", "docx", "xls", "xlsx", "csv", "txt"}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False  # Local HTTP offline deployment
    PERMANENT_SESSION_LIFETIME = 8 * 3600  # 8 hours

    # World reference date per README.txt: "'Today' in this world is early December 2026."
    REFERENCE_TODAY = date(2026, 12, 2)
    FISCAL_PERIOD = "2026-Q4"

    # Optional local mock tools server (tools/mock_tools.py)
    MOCK_TOOLS_URL = os.environ.get("MOCK_TOOLS_URL", "http://127.0.0.1:9000")
    MOCK_TOOLS_TIMEOUT = 0.15  # fast fallback so offline app never stalls when mock_tools.py is off
    MOCK_TOOLS_LOG = MOCK_TOOLS_LOG

    # Default SLA & calendar settings (configurable by Admin)
    DEFAULT_NORMAL_SLA_DAYS = 2
    DEFAULT_URGENT_SLA_DAYS = 1
    DEFAULT_REMINDER_DAY = 2
    DEFAULT_ESCALATION_DAY = 3
    DEFAULT_SPLIT_WINDOW_DAYS = 7
    WORKING_WEEKDAYS = [0, 1, 2, 3, 4]  # Monday=0 .. Friday=4
    HOLIDAYS = []  # e.g., ["2026-10-02", "2026-11-08", "2026-12-25"]

    COMPANY_NAME = "Meridian Components Pvt. Ltd."
    APP_NAME = "Meridian ProcureAI"
    APP_TAGLINE = "Automated Procurement & Purchase Approval Management"

    # Demo account password (clearly documented for local academic/demo use)
    DEMO_MODE = os.environ.get("DEMO_MODE", "true").lower() in ("1", "true", "yes")
    DEMO_PASSWORD = "Password@123"
    ADMIN_PASSWORD = "Admin@123"
