"""API-key authentication for every route.

One shared mechanism for the JSON API and the HTML pages:

- API clients send a key in `Authorization: Bearer <key>` or `X-API-Key: <key>`.
- Browsers sign in once at /login with the same key. That sets a signed,
  HttpOnly session cookie holding a fingerprint of the key (never the key
  itself), so the existing forms, <img> tags and document links keep working.

Keys come from BACKDOCK_API_KEYS (comma-separated, so a key can be rotated by
adding the new one, redeploying, then removing the old one). Removing a key
also invalidates every browser session signed in with it.

Fails closed: outside development/test, a missing BACKDOCK_API_KEYS makes
every protected route answer 503 rather than serving data unauthenticated.
AUTH_DISABLED=true is honoured only when APP_ENV is development or test.
"""

import hashlib
import hmac
import logging
from datetime import timedelta
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    Flask,
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import text

from app.extensions import db

logger = logging.getLogger(__name__)

auth_bp = Blueprint("auth", __name__)

DEV_ENVIRONMENTS = {"development", "test"}

# Probes and the sign-in flow itself. Nothing here returns application data.
# There is no /metrics route: metrics are pushed over OTLP (app/telemetry.py),
# never scraped, so there is nothing for Prometheus to need an exemption for.
EXEMPT_ENDPOINTS = {"auth.healthz", "auth.readyz", "auth.login", "static"}

SESSION_KEY = "auth_key_fingerprint"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def parse_api_keys(raw: str | None) -> list[str]:
    return [key.strip() for key in (raw or "").split(",") if key.strip()]


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _matches_configured_key(candidate: str | None, keys: list[str]) -> bool:
    """Constant-time comparison against every configured key (no early exit,
    so timing doesn't reveal which key, or how much of one, matched)."""
    if not candidate:
        return False
    candidate_bytes = candidate.encode("utf-8")
    matched = False
    for key in keys:
        matched |= hmac.compare_digest(candidate_bytes, key.encode("utf-8"))
    return matched


def _session_is_valid(keys: list[str]) -> bool:
    fingerprint = session.get(SESSION_KEY)
    if not isinstance(fingerprint, str):
        return False
    matched = False
    for key in keys:
        matched |= hmac.compare_digest(fingerprint, _fingerprint(key))
    return matched


def _key_from_headers() -> str | None:
    header = request.headers.get("Authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return request.headers.get("X-API-Key") or None


def _wants_html() -> bool:
    best = request.accept_mimetypes.best_match(["text/html", "application/json"])
    return request.method == "GET" and best == "text/html" and not request.is_json


def _same_origin() -> bool:
    """Cookie-authenticated form posts must come from this site (CSRF guard).
    Browsers always send Origin on cross-site POSTs; header-key clients
    (curl, scripts) don't go through this check at all."""
    origin = request.headers.get("Origin")
    if origin is None or origin == "null":
        site = request.headers.get("Sec-Fetch-Site")
        return site in (None, "same-origin", "none")
    return urlsplit(origin).netloc == request.host


def _safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("pages.index")


def _unauthorized():
    if _wants_html():
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
    response = jsonify({"error": "Authentication required: send 'Authorization: Bearer <key>' or 'X-API-Key: <key>'"})
    response.status_code = 401
    response.headers["WWW-Authenticate"] = 'Bearer realm="backdock"'
    return response


def enforce_authentication():
    if request.endpoint in EXEMPT_ENDPOINTS:
        return None
    if current_app.config["AUTH_DISABLED"]:
        return None

    keys = current_app.config["BACKDOCK_API_KEYS"]
    if not keys:
        return jsonify({"error": "Authentication is not configured on this server (BACKDOCK_API_KEYS is empty)"}), 503

    header_key = _key_from_headers()
    if header_key is not None:
        if _matches_configured_key(header_key, keys):
            g.auth_method = "api_key"
            return None
        return _unauthorized()

    if _session_is_valid(keys):
        if request.method in UNSAFE_METHODS and not _same_origin():
            return jsonify({"error": "Cross-site request rejected"}), 403
        g.auth_method = "session"
        return None

    return _unauthorized()


@auth_bp.route("/healthz", methods=["GET"])
def healthz():
    """Liveness: the process is up and serving. Deliberately touches nothing
    external, so a database blip doesn't get healthy replicas restarted."""
    return jsonify({"status": "ok"})


@auth_bp.route("/readyz", methods=["GET"])
def readyz():
    """Readiness: can this replica actually serve requests (database reachable)?"""
    try:
        db.session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Readiness check failed")
        db.session.rollback()
        return jsonify({"status": "unavailable"}), 503
    return jsonify({"status": "ok"})


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    next_url = _safe_next(request.values.get("next"))
    if current_app.config["AUTH_DISABLED"]:
        return redirect(next_url)

    error = None
    status = 200
    if request.method == "POST":
        keys = current_app.config["BACKDOCK_API_KEYS"]
        candidate = (request.form.get("api_key") or "").strip()
        if not keys:
            error, status = "Sign-in is not configured on this server.", 503
        elif not _same_origin():
            error, status = "Cross-site sign-in rejected.", 403
        elif _matches_configured_key(candidate, keys):
            session.clear()
            session.permanent = True
            session[SESSION_KEY] = _fingerprint(candidate)
            return redirect(next_url)
        else:
            error, status = "That key isn't valid.", 401

    return render_template("login.html", error=error, next_url=next_url), status


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.pop(SESSION_KEY, None)
    return redirect(url_for("auth.login"))


def init_auth(app: Flask) -> None:
    environment = (app.config.get("APP_ENV") or "production").strip().lower()
    keys = parse_api_keys(app.config.get("BACKDOCK_API_KEYS_RAW"))
    disable_requested = str(app.config.get("AUTH_DISABLED_RAW") or "").strip().lower() in ("1", "true", "yes")

    if disable_requested and environment not in DEV_ENVIRONMENTS:
        logger.error(
            "AUTH_DISABLED is set but APP_ENV=%s is not development/test — ignoring it; authentication stays on.",
            environment,
        )
        disable_requested = False

    app.config["APP_ENV"] = environment
    app.config["BACKDOCK_API_KEYS"] = keys
    app.config["AUTH_DISABLED"] = disable_requested

    if disable_requested:
        logger.warning(
            "Authentication is DISABLED (AUTH_DISABLED=true, APP_ENV=%s). Never do this on a reachable host.",
            environment,
        )
    elif not keys:
        logger.error("BACKDOCK_API_KEYS is empty — every protected route will answer 503 until it is set.")

    # Session cookie: signed with SECRET_KEY if given, otherwise with a key
    # derived from the API keys (so rotating the keys also rotates sessions).
    secret = (
        app.config.get("SECRET_KEY")
        or hmac.new(
            b"backdock-session-v1", ",".join(sorted(keys)).encode("utf-8") or b"no-keys", hashlib.sha256
        ).hexdigest()
    )
    app.config["SECRET_KEY"] = secret
    app.config["SESSION_COOKIE_NAME"] = "backdock_session"
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = environment not in DEV_ENVIRONMENTS
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)

    app.register_blueprint(auth_bp)
    app.before_request(enforce_authentication)
