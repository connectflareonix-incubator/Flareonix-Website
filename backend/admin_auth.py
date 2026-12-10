"""Admin sign-in: bcrypt password in MongoDB, short-lived JWT, lockout, and one-time email reset links."""
import os
import re
import uuid
import hashlib
import secrets
import logging
import httpx
from urllib.parse import urlsplit
from datetime import datetime, timezone, timedelta
from html import escape

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pydantic import BaseModel, Field

from email_service import send_email
from turnstile import valid_turnstile_result

logger = logging.getLogger(__name__)

ADMIN_EMAIL = os.environ["ADMIN_EMAIL"].strip().lower()
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
ADMIN_RECOVERY_EMAIL = os.environ["ADMIN_RECOVERY_EMAIL"].strip().lower()
JWT_SECRET = os.environ["JWT_SECRET"]
PUBLIC_SITE_URL = os.environ["PUBLIC_SITE_URL"].rstrip("/")
TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
TURNSTILE_ALLOWED_HOSTNAMES = {
    host.strip().lower().rstrip(".")
    for host in os.environ.get("TURNSTILE_ALLOWED_HOSTNAMES", urlsplit(PUBLIC_SITE_URL).hostname or "").split(",")
    if host.strip()
}

COOKIE = "admin_token"
REAUTH_COOKIE = "admin_reauth"
TOKEN_HOURS = 8
REAUTH_SECONDS = 300
MAX_FAILS = 5
GLOBAL_MAX_FAILS = 25
LOCK_MINUTES = 15
RESET_MINUTES = 30
RESETS_PER_HOUR = 3
EXPIRED = "Your admin session has expired. Please sign in again."


def _now():
    return datetime.now(timezone.utc)


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def _check(pw: str, hashed: str) -> bool:
    try:
        raw = pw.encode("utf-8")
        # bcrypt only processes passwords up to 72 bytes; reject longer values rather than silently truncating.
        if len(raw) > 72:
            return False
        return bcrypt.checkpw(raw, (hashed or "").encode())
    except (ValueError, TypeError):
        return False


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2]}***@{domain}"


def _email_shell(body: str) -> str:
    return (
        '<table role="presentation" width="100%" style="background:#0D0D0D"><tr><td style="padding:32px;'
        'font-family:Arial,sans-serif;color:#F5F5F5">'
        '<p style="font-size:20px;font-weight:bold;color:#FF6B00;margin:0 0 16px">Flareonix Admin</p>'
        f"{body}"
        '<p style="font-size:12px;color:#888;margin-top:24px">Sent by Flareonix. We will never ask you '
        "to share your password by email or phone.</p></td></tr></table>"
    )


class LoginInput(BaseModel):
    email: str = Field(..., max_length=200)
    password: str = Field(..., min_length=1, max_length=200)


class ReauthInput(BaseModel):
    password: str = Field(..., min_length=1, max_length=200)


class ForgotPasswordInput(BaseModel):
    turnstile_token: str = Field(..., min_length=20, max_length=2048)


class ResetInput(BaseModel):
    token: str = Field(..., min_length=20, max_length=200)
    new_password: str = Field(..., min_length=12, max_length=128)


async def ensure_admin_credentials(db):
    """Seed the admin hash. Changing ADMIN_PASSWORD in the hosting settings makes it the new password."""
    await db.login_attempts.create_index("identifier")
    await db.admin_reset_tokens.create_index("expires_at", expireAfterSeconds=0)
    await db.admin_reset_rate_limits.create_index("expires_at", expireAfterSeconds=0)
    await db.admin_reset_tokens.create_index("token_hash")
    await db.admin_reauth_tokens.create_index("jti", unique=True)
    await db.admin_reauth_tokens.create_index("expires_at", expireAfterSeconds=0)
    await db.admin_audit.create_index("created_at")
    doc = await db.admin_credentials.find_one({"email": ADMIN_EMAIL}, {"_id": 0, "env_hash": 1})
    if doc and _check(ADMIN_PASSWORD, doc.get("env_hash")):
        return
    h = _hash(ADMIN_PASSWORD)
    await db.admin_credentials.update_one(
        {"email": ADMIN_EMAIL},
        {"$set": {"email": ADMIN_EMAIL, "password_hash": h, "env_hash": h,
                  "updated_at": _now().isoformat(), "updated_via": "hosting_settings"},
         "$inc": {"token_version": 1}},
        upsert=True,
    )


def build_admin_auth(db):
    router = APIRouter(prefix="/api/admin", tags=["admin-auth"])

    async def audit(action: str, request: Request, detail: str = ""):
        await db.admin_audit.insert_one({
            "id": str(uuid.uuid4()), "action": action, "actor": "admin", "ip": _ip(request),
            "detail": detail[:200], "created_at": _now().isoformat(),
        })

    async def verify_admin(request: Request) -> str:
        token = request.cookies.get(COOKIE)
        if not token:
            raise HTTPException(401, "Admin sign-in required")
        try:
            claims = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise HTTPException(401, EXPIRED)
        doc = await db.admin_credentials.find_one({"email": claims.get("sub")}, {"_id": 0, "token_version": 1})
        if claims.get("type") != "admin" or not doc or doc.get("token_version") != claims.get("ver"):
            raise HTTPException(401, EXPIRED)
        return claims["sub"]

    async def _reserve_reset_quota() -> bool:
        """Atomically reserve one of three reset requests in a rolling hour."""
        now = _now()
        cutoff = now - timedelta(hours=1)
        window_end = now + timedelta(hours=1)
        pipeline = [
            {"$set": {
                "requests": {
                    "$filter": {
                        "input": {"$ifNull": ["$requests", []]},
                        "as": "request_time",
                        "cond": {"$gt": ["$$request_time", cutoff]},
                    }
                },
                "expires_at": window_end,
                "updated_at": now,
            }},
            {"$set": {
                "allowed": {"$lt": [{"$size": "$requests"}, RESETS_PER_HOUR]},
                "requests": {
                    "$cond": [
                        {"$lt": [{"$size": "$requests"}, RESETS_PER_HOUR]},
                        {"$concatArrays": ["$requests", [now]]},
                        "$requests",
                    ]
                },
            }},
        ]
        counters = db.admin_reset_rate_limits
        try:
            doc = await counters.find_one_and_update(
                {"_id": ADMIN_EMAIL}, pipeline, upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            # Concurrent first requests can race to create the fixed-key record.
            doc = await counters.find_one_and_update(
                {"_id": ADMIN_EMAIL}, pipeline, upsert=False,
                return_document=ReturnDocument.AFTER,
            )
        return bool(doc and doc.get("allowed") is True)

    async def _locked(ident: str) -> bool:
        now = _now().isoformat()
        # Read both stores during the compatibility period so pre-deployment lockouts remain active.
        legacy = await db.login_attempts.find_one({"identifier": ident}, {"_id": 0, "locked_until": 1})
        current = await db.admin_login_attempt_counters_v2.find_one(
            {"_id": ident}, {"_id": 0, "locked_until": 1}
        )
        return any(rec and rec.get("locked_until", "") > now for rec in (legacy, current))

    async def _fail(ident: str, limit: int):
        # Seed a new v2 counter from any legacy partial-failure count. The legacy
        # document is never modified; after v2 creation, increments are atomic.
        legacy = await db.login_attempts.find_one(
            {"identifier": ident}, {"_id": 0, "count": 1}
        ) or {}
        legacy_count = max(0, int(legacy.get("count", 0) or 0))
        # The v2 collection uses MongoDB's built-in unique _id index. A single
        # update pipeline increments and applies the threshold atomically.
        now = _now().isoformat()
        lock_until = (_now() + timedelta(minutes=LOCK_MINUTES)).isoformat()
        counters = db.admin_login_attempt_counters_v2
        pipeline = [
            {"$set": {"_next_count": {"$add": [{"$ifNull": ["$count", legacy_count]}, 1]}}},
            {"$set": {
                "count": {"$cond": [{"$gte": ["$_next_count", limit]}, 0, "$_next_count"]},
                "last_failed": now,
                "locked_until": {
                    "$cond": [
                        {"$gte": ["$_next_count", limit]},
                        lock_until,
                        {"$ifNull": ["$locked_until", ""]},
                    ]
                },
            }},
            {"$unset": "_next_count"},
        ]
        try:
            await counters.update_one({"_id": ident}, pipeline, upsert=True)
        except DuplicateKeyError:
            # Two first-time failures can race to upsert the same _id. The winner
            # creates the document; retry the loser's increment without upsert.
            await counters.update_one({"_id": ident}, pipeline, upsert=False)

    async def verify_admin_reauth(request: Request, expected_admin: str):
        token = request.cookies.get(REAUTH_COOKIE)
        if not token:
            raise HTTPException(403, "Fresh password confirmation required")
        try:
            claims = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise HTTPException(403, "Password confirmation expired. Please confirm again.")
        doc = await db.admin_credentials.find_one(
            {"email": claims.get("sub")}, {"_id": 0, "token_version": 1}
        )
        if (claims.get("type") != "admin_reauth" or claims.get("sub") != expected_admin
                or not doc or doc.get("token_version") != claims.get("ver") or not claims.get("jti")):
            raise HTTPException(403, "Password confirmation expired. Please confirm again.")
        # Atomically consume the server-side confirmation record: replay and concurrent reuse fail.
        consumed = await db.admin_reauth_tokens.find_one_and_delete({
            "jti": claims["jti"], "email": expected_admin, "token_version": claims.get("ver"),
            "expires_at": {"$gt": _now()},
        })
        if not consumed:
            raise HTTPException(403, "Password confirmation already used or expired. Please confirm again.")
        return True

    @router.post("/reauthenticate")
    async def reauthenticate(inp: ReauthInput, request: Request, response: Response,
                             admin: str = Depends(verify_admin)):
        ident = f"reauth:{_ip(request)}:{admin}"
        glob = f"reauth:global:{admin}"
        if await _locked(ident) or await _locked(glob):
            raise HTTPException(429, f"Too many failed confirmations. Try again in {LOCK_MINUTES} minutes.")
        doc = await db.admin_credentials.find_one({"email": admin}, {"_id": 0})
        if not doc or not _check(inp.password, doc.get("password_hash", "")):
            await _fail(ident, MAX_FAILS)
            await _fail(glob, GLOBAL_MAX_FAILS)
            await audit("reauth_failed", request, admin)
            raise HTTPException(401, "Password confirmation failed")
        await db.login_attempts.delete_many({"identifier": {"$in": [ident, glob]}})
        await db.admin_login_attempt_counters_v2.delete_many({"_id": {"$in": [ident, glob]}})
        reauth_jti = uuid.uuid4().hex
        token_version = doc.get("token_version", 1)
        expires_at = _now() + timedelta(seconds=REAUTH_SECONDS)
        await db.admin_reauth_tokens.insert_one({
            "jti": reauth_jti, "email": admin, "token_version": token_version,
            "expires_at": expires_at,
        })
        token = jwt.encode(
            {"sub": admin, "type": "admin_reauth", "ver": token_version, "jti": reauth_jti,
             "exp": expires_at},
            JWT_SECRET, algorithm="HS256",
        )
        response.set_cookie(REAUTH_COOKIE, token, httponly=True, secure=True, samesite="lax",
                            max_age=REAUTH_SECONDS, path="/")
        await audit("reauth_success", request, admin)
        return {"success": True, "expires_in": REAUTH_SECONDS}

    @router.post("/login")
    async def login(inp: LoginInput, request: Request, response: Response):
        email = inp.email.strip().lower()
        ident, glob = f"{_ip(request)}:{email}", f"global:{email}"
        if await _locked(ident) or await _locked(glob):
            raise HTTPException(429, f"Too many failed attempts. Try again in {LOCK_MINUTES} minutes or reset your password.")
        doc = await db.admin_credentials.find_one({"email": ADMIN_EMAIL}, {"_id": 0})
        ok = bool(doc) and _check(inp.password, doc["password_hash"]) and email == ADMIN_EMAIL
        if not ok:
            await _fail(ident, MAX_FAILS)
            await _fail(glob, GLOBAL_MAX_FAILS)
            await audit("login_failed", request, email)
            raise HTTPException(401, "Invalid email or password")
        await db.login_attempts.delete_many({"identifier": {"$in": [ident, glob]}})
        await db.admin_login_attempt_counters_v2.delete_many({"_id": {"$in": [ident, glob]}})
        token = jwt.encode({"sub": ADMIN_EMAIL, "type": "admin", "ver": doc.get("token_version", 1),
                            "exp": _now() + timedelta(hours=TOKEN_HOURS)}, JWT_SECRET, algorithm="HS256")
        response.set_cookie(COOKIE, token, httponly=True, secure=True, samesite="lax",
                            max_age=TOKEN_HOURS * 3600, path="/")
        await audit("login_success", request)
        return {"success": True, "email": ADMIN_EMAIL, "expires_in": TOKEN_HOURS * 3600}

    @router.post("/logout")
    async def logout(request: Request, response: Response):
        # Revoke the current token as well as clearing the browser cookie.
        try:
            admin_email = await verify_admin(request)
            await db.admin_credentials.update_one(
                {"email": admin_email}, {"$inc": {"token_version": 1}}
            )
        except HTTPException:
            # Logout remains idempotent for expired or already-invalid sessions.
            pass
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        response.delete_cookie(REAUTH_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return {"success": True}

    @router.get("/verify")
    async def verify(request: Request):
        return {"success": True, "admin": await verify_admin(request)}

    @router.post("/forgot-password")
    async def forgot_password(inp: ForgotPasswordInput, request: Request):
        # Human verification protects the fixed recovery inbox from automated quota exhaustion.
        if not TURNSTILE_SECRET_KEY:
            logger.error("Admin password recovery is disabled: TURNSTILE_SECRET_KEY is not configured")
            raise HTTPException(503, "Password recovery protection is not configured. Contact the site administrator.")
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                verify_response = await client.post(
                    "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                    data={"secret": TURNSTILE_SECRET_KEY, "response": inp.turnstile_token},
                )
            verify_response.raise_for_status()
            challenge = verify_response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Turnstile verification unavailable: %s", type(exc).__name__)
            raise HTTPException(503, "Human verification is temporarily unavailable. Please try again.")
        if not valid_turnstile_result(challenge, TURNSTILE_ALLOWED_HOSTNAMES):
            await audit("reset_challenge_rejected", request)
            raise HTTPException(403, "Human verification failed. Please try again.")
        if not await _reserve_reset_quota():
            await audit("reset_throttled", request)
            raise HTTPException(429, "Reset links were sent recently. Check the recovery inbox or try again in an hour.")
        credential = await db.admin_credentials.find_one(
            {"email": ADMIN_EMAIL}, {"_id": 0, "token_version": 1}
        )
        if not credential:
            logger.error("Admin password recovery has no configured credential record")
            raise HTTPException(503, "Password recovery is temporarily unavailable. Contact the site administrator.")
        reset_version = credential.get("token_version", 1)
        raw = secrets.token_urlsafe(32)
        await db.admin_reset_tokens.insert_one({
            "token_hash": _sha(raw), "used": False, "token_version": reset_version,
            "created_at": _now().isoformat(),
            "expires_at": _now() + timedelta(minutes=RESET_MINUTES),
        })
        link = f"{PUBLIC_SITE_URL}/admin/reset-password#token={raw}"
        body = (
            "<p>Someone asked to reset the Flareonix admin password.</p>"
            f'<p><a href="{escape(link)}" style="display:inline-block;background:#FF6B00;color:#ffffff;'
            'padding:12px 20px;border-radius:24px;text-decoration:none;font-weight:bold">Choose a new password</a></p>'
            f"<p>This link works once and expires in {RESET_MINUTES} minutes. If you did not ask for this, "
            "ignore this email and the current password keeps working.</p>"
        )
        try:
            await send_email(to=ADMIN_RECOVERY_EMAIL, subject="Reset your Flareonix admin password",
                             html=_email_shell(body))
        except Exception as exc:
            # Do not leave a usable reset token behind when delivery fails.
            try:
                await db.admin_reset_tokens.delete_one({
                    "token_hash": _sha(raw), "used": False,
                })
            except Exception as cleanup_exc:
                logger.error("Could not clean up undelivered admin reset token: %s",
                             type(cleanup_exc).__name__)
            try:
                await audit("reset_delivery_failed", request, type(exc).__name__)
            except Exception:
                logger.warning("Could not record admin reset delivery failure")
            raise
        try:
            await audit("reset_requested", request)
        except Exception as exc:
            # Email delivery is already complete; an audit outage must not
            # misreport the recovery request as undelivered.
            logger.error("Admin reset email sent, but request audit failed: %s",
                         type(exc).__name__)
        return {"success": True, "sent_to": _mask(ADMIN_RECOVERY_EMAIL), "expires_minutes": RESET_MINUTES}

    @router.post("/reset-password")
    async def reset_password(inp: ResetInput, request: Request, response: Response):
        pw = inp.new_password
        if len(pw.encode("utf-8")) > 72:
            raise HTTPException(400, "Password must be no more than 72 UTF-8 bytes")
        if not (re.search(r"[A-Za-z]", pw) and re.search(r"\d", pw)):
            raise HTTPException(400, "Use at least 12 characters, including letters and numbers")
        rec = await db.admin_reset_tokens.find_one_and_update(
            {"token_hash": _sha(inp.token), "used": False, "expires_at": {"$gt": _now()}},
            {"$set": {"used": True, "used_at": _now().isoformat()}},
        )
        if not rec:
            raise HTTPException(409, "This reset link is invalid, already used or expired. Request a new one.")
        # Revoke every outstanding reset link before changing the password. If the
        # credential update then fails, no older link remains usable as a fallback.
        await db.admin_reset_tokens.update_many({"used": False}, {"$set": {"used": True}})
        try:
            expected_version = rec.get("token_version", 1)
            version_filter = {"email": ADMIN_EMAIL, "token_version": expected_version}
            # Support legacy credential documents that predate token_version.
            if expected_version == 1:
                version_filter = {
                    "email": ADMIN_EMAIL,
                    "$or": [{"token_version": 1}, {"token_version": {"$exists": False}}],
                }
            result = await db.admin_credentials.update_one(
                version_filter,
                {"$set": {"password_hash": _hash(pw), "updated_at": _now().isoformat(), "updated_via": "reset_link"},
                 "$inc": {"token_version": 1}},
            )
            if result.matched_count != 1:
                logger.warning("Admin password reset token was superseded by another credential change")
                raise HTTPException(409, "This reset link has been superseded. Request a new one.")
        except HTTPException:
            raise
        except Exception as exc:
            # The reset token remains consumed. Never reactivate it after an ambiguous
            # database failure because the password update may have committed.
            logger.error("Admin password reset update failed: %s", type(exc).__name__)
            raise HTTPException(
                503,
                "We could not confirm the password update. Request a fresh reset link before trying again.",
            ) from exc
        # The credential update above is authoritative. Ancillary cleanup and
        # notifications must not turn a completed password change into a false failure.
        try:
            await db.login_attempts.delete_many({})
            await db.admin_login_attempt_counters_v2.delete_many({})
        except Exception as exc:
            logger.error("Admin password changed, but login lockout cleanup failed: %s",
                         type(exc).__name__)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        response.delete_cookie(REAUTH_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        try:
            await audit("password_reset", request)
        except Exception as exc:
            logger.error("Admin password changed, but audit logging failed: %s",
                         type(exc).__name__)
        notice = ("<p>The Flareonix admin password was just changed using a reset link, and all admin "
                  "sessions were signed out.</p><p>If this was not you, request a new reset link straight away.</p>")
        try:
            await send_email(to=ADMIN_RECOVERY_EMAIL, subject="Your Flareonix admin password was changed",
                             html=_email_shell(notice))
        except Exception as exc:
            logger.warning("Password-changed notice could not be emailed: %s", type(exc).__name__)
        return {"success": True}

    return router, verify_admin, verify_admin_reauth
