import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get("MSMS_SECRET_KEY", "msms-dev-secret-key-change-in-prod")
    DATABASE_PATH = os.environ.get("MSMS_DB_PATH", os.path.join(BASE_DIR, "msms.db"))
    NEAR_EXPIRY_DAYS = int(os.environ.get("MSMS_NEAR_EXPIRY_DAYS", "30"))
    TESTING = False


class TestConfig(Config):
    TESTING = True
    DATABASE_PATH = ":memory:"
