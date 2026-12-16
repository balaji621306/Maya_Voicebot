import atexit
import os
import shutil
import subprocess
import threading
import time
import webbrowser
from flask import Flask, jsonify
from config import Config, _read_ngrok_url
from database.database import init_db
from database.seed_data import seed
from routes.webhook_routes import webhook_bp
from routes.demo_routes import demo_bp
from utils.logger import logger


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

    @app.after_request
    def add_no_cache_headers(response):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response

    # Initialize DB
    try:
        init_db()
        seed()
        logger.info("Database initialized.")
    except Exception as e:
        logger.warning(f"DB init note: {e}")

    # Register Blueprints
    app.register_blueprint(webhook_bp)
    app.register_blueprint(demo_bp)

    @app.route("/health")
    def health():
        return jsonify({
            "status": "healthy",
            "service": "kapture-voicebot",
            "public_url": Config.get_public_url(),
            "twilio_configured": Config.twilio_configured(),
        })

    return app


app = create_app()


def _ensure_ngrok_tunnel():
    """Start ngrok automatically using NGROK_AUTHTOKEN if no live tunnel is running."""
    if os.getenv("PUBLIC_URL", "").strip():
        return
    if _read_ngrok_url():
        return

    ngrok_exe = shutil.which("ngrok")
    if not ngrok_exe:
        logger.warning("ngrok executable not found in PATH; skipping tunnel startup.")
        return

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    if Config.NGROK_AUTHTOKEN:
        subprocess.run(
            [ngrok_exe, "config", "add-authtoken", Config.NGROK_AUTHTOKEN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
        )

    cmd = [ngrok_exe, "http", str(Config.FLASK_PORT)]
    if Config.NGROK_DOMAIN:
        cmd.extend(["--domain", Config.NGROK_DOMAIN])

    logger.info("Starting Ngrok Tunnel...")
    proc = subprocess.Popen(
        cmd,
        cwd=Config.BASE_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
    )
    atexit.register(lambda: proc.poll() is None and proc.terminate())

    for _ in range(16):
        if _read_ngrok_url():
            break
        time.sleep(0.5)


if __name__ == "__main__":
    _ensure_ngrok_tunnel()
    public_url = Config.get_public_url()
    local_url = f"http://127.0.0.1:{Config.FLASK_PORT}/demo/maya"
    logger.info(f"Starting Kapture Voicebot Server on port {Config.FLASK_PORT}...")
    logger.info(f"Public Live Dashboard: {public_url}/demo/maya")
    logger.info(f"Local Dashboard: {local_url}")

    timer = threading.Timer(1.2, webbrowser.open, args=[local_url])
    timer.daemon = True
    timer.start()

    app.run(host="0.0.0.0", port=Config.FLASK_PORT, debug=False, threaded=True, use_reloader=False)
