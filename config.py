import json
import os
import time
import urllib.request
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

_NGROK_CACHE = {"url": "", "checked_at": 0.0}


def _read_ngrok_url(force: bool = False) -> str:
    """Query local ngrok agent API (port 4040) with a 30s in-memory cache."""
    now = time.time()
    if not force and _NGROK_CACHE["url"] and (now - _NGROK_CACHE["checked_at"] < 30.0):
        return _NGROK_CACHE["url"]
    try:
        with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for tunnel in data.get("tunnels", []):
                pub = tunnel.get("public_url", "")
                if pub.startswith("https://"):
                    _NGROK_CACHE["url"] = pub.rstrip("/")
                    _NGROK_CACHE["checked_at"] = now
                    return _NGROK_CACHE["url"]
            for tunnel in data.get("tunnels", []):
                pub = tunnel.get("public_url", "")
                if pub:
                    _NGROK_CACHE["url"] = pub.rstrip("/")
                    _NGROK_CACHE["checked_at"] = now
                    return _NGROK_CACHE["url"]
    except Exception:
        pass
    return _NGROK_CACHE["url"]


class Config:
    FLASK_ENV = os.getenv("FLASK_ENV", "development")
    FLASK_PORT = int(os.getenv("FLASK_PORT", 5000))
    SECRET_KEY = os.getenv("SECRET_KEY", "kapture-dev-secret-key")

    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    DATABASE_URI = os.getenv("DATABASE_URI", f"sqlite:///{os.path.join(BASE_DIR, 'instance', 'kapture.db')}")

    # Ngrok Configuration
    NGROK_AUTHTOKEN = os.getenv("NGROK_AUTHTOKEN", "").strip()
    NGROK_DOMAIN = os.getenv("NGROK_DOMAIN", "").strip()

    # Twilio Voice Configuration
    TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    TWILIO_PHONE_NUMBER = os.getenv("TWILIO_PHONE_NUMBER", "").strip()
    TRIAL_FROM_NUMBERS = os.getenv("TRIAL_FROM_NUMBERS", "").strip()

    @classmethod
    def get_from_number(cls, customer_id: str = "", override: str | None = None) -> str:
        """Resolve From number, supporting per-customer numbers."""
        if override and override.strip():
            return override.strip()
        for entry in cls.TRIAL_FROM_NUMBERS.split(","):
            if ":" in entry:
                cid, number = entry.split(":", 1)
                if cid.strip() == customer_id and number.strip():
                    return number.strip()
        return cls.TWILIO_PHONE_NUMBER

    # Call Flow Defaults
    DEFAULT_LANGUAGE = os.getenv("DEFAULT_LANGUAGE", "en").strip() or "en"
    RING_TIMEOUT_SECONDS = int(os.getenv("RING_TIMEOUT_SECONDS", "30"))
    GATHER_TIMEOUT_SECONDS = int(os.getenv("GATHER_TIMEOUT_SECONDS", "6"))
    NO_RESPONSE_RETRIES = max(1, int(os.getenv("NO_RESPONSE_RETRIES", "3")))
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    # Payment link sent in the SMS / WhatsApp body.
    PAYMENT_LINK = os.getenv("PAYMENT_LINK", "").strip()
    UPI_ID = os.getenv("UPI_ID", "").strip()

    # Fast2SMS - payment link SMS delivery.
    SMS_ENABLED = os.getenv("SMS_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )
    FAST2SMS_API_KEY = os.getenv("FAST2SMS_API_KEY", "").strip()
    FAST2SMS_ROUTE = os.getenv("FAST2SMS_ROUTE", "q").strip()

    # Meta WhatsApp Cloud API - payment link delivery channel.
    WHATSAPP_ENABLED = os.getenv("WHATSAPP_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    WHATSAPP_BUSINESS_ACCOUNT_ID = os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "").strip()
    WHATSAPP_MESSAGE_ACCOUNT_ID = os.getenv("WHATSAPP_MESSAGE_ACCOUNT_ID", "").strip()
    WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    WHATSAPP_GRAPH_VERSION = os.getenv("WHATSAPP_GRAPH_VERSION", "v26.0").strip()
    WHATSAPP_TEMPLATE_NAME = os.getenv("WHATSAPP_TEMPLATE_NAME", "").strip()
    WHATSAPP_TEMPLATE_LANG = os.getenv("WHATSAPP_TEMPLATE_LANG", "en").strip()
    WHATSAPP_TEMPLATE_PARAMS = os.getenv("WHATSAPP_TEMPLATE_PARAMS", "link").strip()

    @classmethod
    def twilio_configured(cls) -> bool:
        return bool(cls.TWILIO_ACCOUNT_SID and cls.TWILIO_AUTH_TOKEN and cls.TWILIO_PHONE_NUMBER)

    @classmethod
    def get_public_url(cls) -> str:
        """Resolve active public URL from env, ngrok domain, or cached ngrok agent API."""
        env_url = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
        if env_url:
            return env_url
        ngrok_domain = os.getenv("NGROK_DOMAIN", "").strip()
        if ngrok_domain:
            return f"https://{ngrok_domain}"
        ngrok_url = _read_ngrok_url()
        if ngrok_url:
            return ngrok_url
        return f"http://127.0.0.1:{cls.FLASK_PORT}"
