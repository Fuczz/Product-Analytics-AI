"""FastAPI storefront, commerce analytics, authentication and staff RBAC."""
import hashlib
import hmac
import json
import os
import re
import secrets
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import ai, analytics as an
from .db import engine
from .logging_config import configure_logging
from .schemas import EventIn

configure_logging()

PRODUCTION = os.getenv("APP_ENV", "development").lower() == "production"
SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
WRITE_KEY = os.getenv("WRITE_KEY", "demo-write-key")
logger = logging.getLogger("moc_market")
if PRODUCTION:
    required = ("JWT_SECRET", "WRITE_KEY", "POSTGRES_PASSWORD", "DASH_USERNAME", "DASH_PASSWORD", "DASH_SECRET_KEY",
                "BOOTSTRAP_ADMIN_USERNAME", "BOOTSTRAP_ADMIN_PASSWORD")
    missing = [name for name in required if not os.getenv(name)]
    weak = {"dev-secret-change-me", "demo-write-key", "dashboard123", "dev-only-change-before-deploy"}
    secrets_to_check = [SECRET, WRITE_KEY, os.getenv("DASH_SECRET_KEY", ""), os.getenv("POSTGRES_PASSWORD", "")]
    placeholders = any(value.startswith("REPLACE_WITH") for value in [*secrets_to_check,
                      os.getenv("DASH_PASSWORD", ""), os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")])
    if (missing or placeholders or any(value in weak or len(value) < 32 for value in secrets_to_check[:3])
            or len(secrets_to_check[3]) < 16 or len(set(secrets_to_check)) != len(secrets_to_check)):
        raise RuntimeError(f"Invalid production secrets/configuration; missing={missing}, secrets must be unique and >=32 chars")
    if os.getenv("DASH_PASSWORD") in weak or len(os.getenv("DASH_SECRET_KEY", "")) < 32 or len(os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")) < 12:
        raise RuntimeError("Production Dash/admin credentials do not meet minimum strength")

DEMO_USERS = ([ (os.getenv("BOOTSTRAP_ADMIN_USERNAME", "admin"), os.getenv("BOOTSTRAP_ADMIN_PASSWORD", ""), "admin") ]
              if PRODUCTION else [("admin@moc.com", "admin@123", "admin"), ("product", "product123", "product"),
                                 ("marketing", "marketing123", "marketing")])
DEMO_EMAIL_DOMAIN = os.getenv("DEMO_STAFF_EMAIL_DOMAIN", "@moc.com")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DEFAULT_ROLE_PERMISSIONS = {
    "admin": ["overview:view", "funnel:view", "funnel:export", "retention:view", "segments:view", "journey:view",
              "alerts:view", "alerts:run", "ai:generate", "ab_brief:generate", "tracking:view", "tracking:manage",
              "users:manage", "roles:manage", "audit:view", "settings:edit", "catalog:view", "catalog:manage",
              "orders:view", "orders:manage", "customers:view", "promotions:view", "promotions:manage",
              "campaigns:recipients:export", "reviews:view", "reviews:manage"],
    "product": ["overview:view", "funnel:view", "retention:view", "segments:view", "journey:view", "alerts:view",
                "ai:generate", "ab_brief:generate", "tracking:view", "catalog:view", "catalog:manage",
                "reviews:view", "reviews:manage"],
    "marketing": ["overview:view", "funnel:view", "segments:view", "ab_brief:generate", "catalog:view",
                  "promotions:view", "promotions:manage", "campaigns:recipients:export"],
}

app = FastAPI(title="Commerce Product Analytics", docs_url=None if PRODUCTION else "/docs",
              redoc_url=None if PRODUCTION else "/redoc", openapi_url=None if PRODUCTION else "/openapi.json")
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
origins = [o.strip() for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:8501,http://127.0.0.1:8501"
).split(",") if o.strip()]
if PRODUCTION and ("*" in origins or not origins):
    raise RuntimeError("Production CORS_ORIGINS must list explicit HTTPS origins")
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type", "X-Write-Key"], allow_credentials=True)
bearer = HTTPBearer(auto_error=False)


@app.exception_handler(HTTPException)
async def http_error_page(request: Request, exc: HTTPException):
    if request.url.path.startswith("/shop") and "text/html" in request.headers.get("accept", ""):
        from fastapi.templating import Jinja2Templates
        templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
        if exc.status_code == 404:
            return templates.TemplateResponse(request, "errors/404.html", {
                "request":request, "customer_id":None, "cart_count":0, "layout_categories":[], "csrf_token":""
            }, status_code=404)
        if exc.status_code == 403:
            return templates.TemplateResponse(request, "errors/403.html", {
                "request":request, "customer_id":None, "cart_count":0, "layout_categories":[], "csrf_token":"",
                "message":exc.detail
            }, status_code=403)
        if exc.status_code >= 500:
            return templates.TemplateResponse(request, "errors/500.html", {
                "request":request, "customer_id":None, "cart_count":0, "layout_categories":[], "csrf_token":""
            }, status_code=exc.status_code)
    return JSONResponse({"detail":exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(Exception)
async def unexpected_error_page(request: Request, exc: Exception):
    if request.url.path.startswith("/shop") and "text/html" in request.headers.get("accept", ""):
        from fastapi.templating import Jinja2Templates
        templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
        return templates.TemplateResponse(request, "errors/500.html", {
            "request":request, "customer_id":None, "cart_count":0, "layout_categories":[], "csrf_token":""
        }, status_code=500)
    return JSONResponse({"detail":"Internal Server Error"}, status_code=500)


def hash_pw(p: str) -> str:
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac("sha256",p.encode(),salt,310_000)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def verify_pw(password:str,stored:str)->bool:
    if stored.startswith("pbkdf2_sha256$"):
        try:
            _,salt,digest=stored.split("$")
            calculated=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),310_000).hex()
            return hmac.compare_digest(calculated,digest)
        except (ValueError,TypeError):
            return False
    # Upgrade hashes made by the earlier classroom prototype after a valid login.
    legacy=hashlib.sha256((SECRET+password).encode()).hexdigest()
    return hmac.compare_digest(legacy,stored)


@app.on_event("startup")
def seed_users():
    with engine.begin() as c:
        # A transaction-scoped advisory lock prevents simultaneous migration runs across API workers.
        c.execute(text("SELECT pg_advisory_xact_lock(712034251)"))
        migration_dir = Path(__file__).parent / "migrations"
        for migration_file in sorted(migration_dir.glob("[0-9]*.sql")):
            migration = migration_file.read_text(encoding="utf-8")
            for statement in migration.split(";"):
                if statement.strip():
                    c.exec_driver_sql(statement)
        c.execute(text("ALTER TABLE app_users DROP CONSTRAINT IF EXISTS app_users_role_check"))
        c.execute(text("""CREATE TABLE IF NOT EXISTS app_roles (
            name TEXT PRIMARY KEY, permissions JSONB NOT NULL DEFAULT '[]', system BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now())"""))
        c.execute(text("""CREATE TABLE IF NOT EXISTS audit_logs (
            id BIGSERIAL PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), actor TEXT,
            action TEXT NOT NULL, target TEXT, result TEXT NOT NULL DEFAULT 'success', ip TEXT)"""))
        c.execute(text("""CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY, value JSONB NOT NULL DEFAULT '{}'::jsonb, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"""))
        for role, permissions in DEFAULT_ROLE_PERMISSIONS.items():
            c.execute(text("INSERT INTO app_roles(name,permissions,system) VALUES (:n,CAST(:p AS jsonb),TRUE) "
                           "ON CONFLICT(name) DO UPDATE SET permissions=EXCLUDED.permissions,system=TRUE"),
                      {"n": role, "p": json.dumps(permissions)})
        c.execute(text("ALTER TABLE app_users ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE"))
        c.execute(text("DELETE FROM analytics.alerts a USING analytics.alerts b WHERE a.metric=b.metric AND a.day=b.day AND a.id>b.id"))
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_alerts_metric_day ON analytics.alerts(metric,day)"))
        for u, p, r in DEMO_USERS:
            c.execute(text("INSERT INTO app_users(username,password_hash,role,active) VALUES (:u,:h,:r,TRUE) ON CONFLICT(username) DO NOTHING"),
                      {"u": u, "h": hash_pw(p), "r": r})
        if not PRODUCTION:
            # Demo staff can also sign in by email; never overwrite an email set by an admin.
            for u, _, _ in DEMO_USERS:
                c.execute(text("""UPDATE app_users SET email=:e WHERE username=:u AND email IS NULL
                    AND NOT EXISTS (SELECT 1 FROM app_users WHERE lower(email)=lower(:e))"""),
                          {"u": u, "e": u if "@" in u else f"{u}{DEMO_EMAIL_DOMAIN}"})
        if PRODUCTION:
            # Apply the bootstrap credential once. Runtime restarts must not reset
            # a password changed later through the staff account workflow.
            bootstrap = os.environ["BOOTSTRAP_ADMIN_USERNAME"]
            configured = c.execute(text("SELECT value FROM app_settings WHERE key='production.bootstrap_admin_configured'")).scalar()
            if not configured:
                c.execute(text("""INSERT INTO app_users(username,password_hash,role,active)
                    VALUES (:u,:h,'admin',TRUE) ON CONFLICT(username) DO UPDATE SET
                    password_hash=EXCLUDED.password_hash,role='admin',active=TRUE"""),
                          {"u": bootstrap, "h": hash_pw(os.environ["BOOTSTRAP_ADMIN_PASSWORD"])})
                c.execute(text("""INSERT INTO app_settings(key,value,updated_at)
                    VALUES ('production.bootstrap_admin_configured','true'::jsonb,now())
                    ON CONFLICT(key) DO UPDATE SET value='true'::jsonb,updated_at=now()"""))
            c.execute(text("""UPDATE app_users SET active=FALSE
                WHERE username IN ('admin','product','marketing') AND username<>:bootstrap"""),
                      {"bootstrap": bootstrap})
        else:
            # Retire the old local demo identity after switching staff login to an email-shaped username.
            c.execute(text("UPDATE app_users SET active=FALSE WHERE username='admin'"))
    # Load the local text model before accepting traffic so the first buyer
    # search does not pay the model/ONNX cold-start cost. Keep the API usable
    # with keyword fallback if model download or initialization is unavailable.
    try:
        from .embeddings import get_embedding_provider
        get_embedding_provider().embed_query("mộc market tìm kiếm sản phẩm")
        logger.info("Local text search embedding model is ready")
    except Exception as exc:
        logger.warning("Local text search model warmup failed; keyword fallback remains available (%s)",
                       type(exc).__name__)
    try:
        from .multimodal import embed_text_clip
        embed_text_clip("tìm sản phẩm phù hợp tại Mộc Market")
        logger.info("Local CLIP text retrieval model is ready")
    except Exception as exc:
        logger.warning("CLIP text retrieval warmup failed; multilingual catalog search remains available (%s)",
                       type(exc).__name__)
    try:
        from .multimodal import warm_image_embedding_model
        warm_image_embedding_model()
        logger.info("Local CLIP image retrieval model is ready")
    except Exception as exc:
        logger.warning("CLIP image retrieval warmup failed; image search will report unavailable (%s)",
                       type(exc).__name__)
    if PRODUCTION:
        logger.info("Production API initialized; demo users are disabled")


# ---------------- RBAC ----------------
def require(*roles: str):
    def dep(request: Request, c: HTTPAuthorizationCredentials | None = Depends(bearer)):
        # Prefer the shared HttpOnly staff cookie so a staff member signed in
        # on the storefront can open the admin site without signing in again.
        candidates = [request.cookies.get("analytics_staff_session", ""), c.credentials if c else ""]
        p = None
        for token in candidates:
            if not token:
                continue
            try:
                decoded = jwt.decode(token, SECRET, algorithms=["HS256"])
            except jwt.PyJWTError:
                continue
            if decoded.get("scope") == "staff":
                p = decoded
                break
        if p is None:
            raise HTTPException(401, "Token không hợp lệ hoặc đã hết hạn")
        with engine.connect() as conn:
            row = conn.execute(text("SELECT role,active,email FROM app_users WHERE username=:u"), {"u": p.get("sub")}).first()
        if not row:
            raise HTTPException(401, "Tài khoản không còn tồn tại")
        if not row[1]:
            raise HTTPException(401, "Tài khoản đã bị khóa")
        p["role"] = row[0]
        p["email"] = row[2]
        if roles and not set(roles).issuperset(ALL) and p["role"] not in roles:
            raise HTTPException(403, f"Vai trò '{p['role']}' không có quyền truy cập")
        with engine.connect() as conn:
            rp = conn.execute(text("SELECT permissions FROM app_roles WHERE name=:r"), {"r": p["role"]}).first()
        p["permissions"] = rp[0] if rp else []
        return p
    return dep


def authorize(permission: str):
    def dep(user=Depends(require(*ALL))):
        if permission not in user.get("permissions", []):
            raise HTTPException(403, f"Thiếu quyền '{permission}'")
        return user
    return dep


def audit(actor: str | None, action: str, target: str | None = None, result: str = "success", ip: str | None = None):
    with engine.begin() as c:
        c.execute(text("INSERT INTO audit_logs(actor,action,target,result,ip) VALUES (:a,:x,:t,:r,:i)"),
                  {"a": actor, "x": action, "t": target, "r": result, "i": ip})


ALL = ("product", "marketing", "admin")
PA = ("product", "admin")


class Login(BaseModel):
    username: str
    password: str


class AdminUserCreate(BaseModel):
    username: str
    password: str
    role: str
    email: str | None = None


def normalize_email(value: str | None) -> str | None:
    """Return a trimmed, lower-cased email or None for blank; reject malformed input."""
    value = (value or "").strip().lower()
    if not value:
        return None
    if len(value) > 254 or not EMAIL_RE.match(value):
        raise HTTPException(422, "Email không hợp lệ")
    return value


def ensure_identity_free(c, *, email: str | None = None, username: str | None = None,
                         exclude_username: str | None = None) -> None:
    """Usernames and emails share one sign-in field, so neither may collide with the other."""
    if email:
        clash = c.execute(text("""SELECT 1 FROM app_users WHERE (lower(email)=:e OR lower(username)=:e)
            AND username IS DISTINCT FROM :x"""), {"e": email, "x": exclude_username}).first()
        if clash:
            raise HTTPException(409, "Email đã được dùng cho tài khoản khác")
    if username:
        clash = c.execute(text("SELECT 1 FROM app_users WHERE lower(email)=lower(:u)"), {"u": username}).first()
        if clash:
            raise HTTPException(409, "Tên tài khoản trùng với email của tài khoản khác")


class AdminRoleCreate(BaseModel):
    name: str
    permissions: list[str] = Field(default_factory=list)


class SegmentCampaignCreate(BaseModel):
    name: str = Field(min_length=2,max_length=100)
    segment_key: str
    control_share: float = Field(default=0.2,ge=0.1,le=0.5)


class SegmentCampaignExposure(BaseModel):
    customer_ids: list[UUID] = Field(min_length=1,max_length=5000)


@app.post("/auth/login")
def login(b: Login, request: Request, response: Response):
    # The ``username`` field accepts either the username or the account email.
    identifier = b.username.strip()
    client_ip = (request.headers.get("x-forwarded-for") or
                 (request.client.host if request.client else "unknown")).split(",", 1)[0].strip()
    with engine.connect() as c:
        attempts = c.execute(text("""SELECT count(*) FILTER (WHERE actor=:u),
            count(*) FILTER (WHERE ip=:ip) FROM audit_logs WHERE action='login' AND target='auth'
            AND result='failure' AND created_at>=now()-interval '15 minutes'"""),
            {"u":identifier,"ip":client_ip}).one()
        if attempts[0] >= 5 or attempts[1] >= 20:
            raise HTTPException(429, "Quá nhiều lần đăng nhập thất bại. Vui lòng thử lại sau 15 phút.",
                                headers={"Retry-After":"900"})
        row = c.execute(text("""SELECT username,role,password_hash FROM app_users
            WHERE active=TRUE AND (username=:u OR (email IS NOT NULL AND lower(email)=lower(:u)))
            ORDER BY (username=:u) DESC LIMIT 1"""), {"u": identifier}).first()
    if not row or not verify_pw(b.password,row[2]):
        audit(identifier, "login", "auth", "failure", client_ip)
        raise HTTPException(401, "Sai tài khoản hoặc mật khẩu")
    username = row[0]
    if not row[2].startswith("pbkdf2_sha256$"):
        with engine.begin() as c:
            c.execute(text("UPDATE app_users SET password_hash=:h WHERE username=:u"),
                      {"u":username,"h":hash_pw(b.password)})
    audit(username, "login", "auth", "success", client_ip)
    exp = datetime.now(timezone.utc) + timedelta(hours=8)
    token = jwt.encode({"sub": username, "role": row[1], "scope": "staff", "exp": exp}, SECRET, algorithm="HS256")
    response.set_cookie("analytics_staff_session", token, max_age=8 * 60 * 60, httponly=True,
                        secure=(os.getenv("COOKIE_SECURE", "false").lower() == "true" or
                                request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower() == "https"),
                        samesite="lax", path="/")
    return {"token": token, "role": row[1]}


@app.get("/auth/me")
def auth_me(user=Depends(require(*ALL))):
    return {"username": user["sub"], "email": user.get("email"), "role": user["role"],
            "permissions": user["permissions"], "scope": {"type": "all"}}


@app.post("/auth/logout")
def auth_logout(response: Response, user=Depends(require(*ALL))):
    audit(user["sub"], "logout", "auth")
    response.delete_cookie("analytics_staff_session", path="/")
    return {"ok": True}


@app.post("/auth/refresh")
def auth_refresh(request: Request, response: Response, user=Depends(require(*ALL))):
    exp = datetime.now(timezone.utc) + timedelta(hours=8)
    token = jwt.encode({"sub": user["sub"], "role": user["role"], "scope": "staff", "exp": exp}, SECRET, algorithm="HS256")
    response.set_cookie("analytics_staff_session", token, max_age=8 * 60 * 60, httponly=True,
                        secure=(os.getenv("COOKIE_SECURE", "false").lower() == "true" or
                                request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower() == "https"),
                        samesite="lax", path="/")
    return {"token": token}


@app.get("/admin/users", dependencies=[Depends(authorize("users:manage"))])
def admin_users():
    with engine.connect() as c:
        rows = c.execute(text("SELECT username, role, active, email FROM app_users ORDER BY username")).all()
    return [{"username": r[0], "role": r[1], "active": r[2], "email": r[3]} for r in rows]


@app.post("/admin/users", dependencies=[Depends(authorize("users:manage"))])
def admin_create_user(b: AdminUserCreate, user=Depends(authorize("users:manage"))):
    if len(b.username.strip()) < 3 or len(b.username) > 64:
        raise HTTPException(422, "Tên tài khoản phải có 3-64 ký tự")
    if len(b.password) < 8:
        raise HTTPException(422, "Mật khẩu phải có ít nhất 8 ký tự")
    email = normalize_email(b.email)
    username = b.username.strip()
    with engine.begin() as c:
        role_exists = c.execute(text("SELECT 1 FROM app_roles WHERE name=:r"), {"r": b.role}).first()
        if not role_exists:
            raise HTTPException(422, "Vai trò không tồn tại")
        exists = c.execute(text("SELECT 1 FROM app_users WHERE username=:u"), {"u": username}).first()
        if exists:
            raise HTTPException(409, "Tên tài khoản đã tồn tại")
        ensure_identity_free(c, email=email, username=username)
        c.execute(text("INSERT INTO app_users(username,password_hash,role,email) VALUES (:u,:h,:r,:e)"),
                  {"u": username, "h": hash_pw(b.password), "r": b.role, "e": email})
    audit(user["sub"], "user_create", username)
    return {"username": username, "role": b.role, "email": email}


@app.patch("/admin/users/{username}", dependencies=[Depends(authorize("users:manage"))])
def admin_update_user(username: str, role: str | None = None, email: str | None = None,
                      user=Depends(authorize("users:manage"))):
    """Change a staff account's role and/or email (``email=`` empty clears it)."""
    if role is None and email is None:
        raise HTTPException(422, "Cần truyền role hoặc email")
    new_email = normalize_email(email) if email is not None else None
    with engine.begin() as c:
        current = c.execute(text("SELECT role,email FROM app_users WHERE username=:u"), {"u": username}).first()
        if not current:
            raise HTTPException(404, "Không tìm thấy tài khoản")
        if role is not None:
            role_exists = c.execute(text("SELECT 1 FROM app_roles WHERE name=:r"), {"r": role}).first()
            if not role_exists:
                raise HTTPException(422, "Vai trò không tồn tại")
            if current[0] == "admin" and role != "admin":
                admins = c.execute(text("SELECT count(*) FROM app_users WHERE role='admin'")).scalar_one()
                if admins <= 1:
                    raise HTTPException(409, "Không thể hạ quyền admin cuối cùng của hệ thống")
            c.execute(text("UPDATE app_users SET role=:r WHERE username=:u"), {"r": role, "u": username})
        if email is not None:
            ensure_identity_free(c, email=new_email, exclude_username=username)
            c.execute(text("UPDATE app_users SET email=:e WHERE username=:u"), {"e": new_email, "u": username})
    if role is not None:
        audit(user["sub"], "user_role_update", username + ":" + role)
    if email is not None:
        audit(user["sub"], "user_email_update", username)
    return {"username": username, "role": role or current[0],
            "email": new_email if email is not None else current[1]}


@app.delete("/admin/users/{username}", dependencies=[Depends(authorize("users:manage"))])
def admin_delete_user(username: str, user=Depends(authorize("users:manage"))):
    if username == user["sub"]:
        raise HTTPException(409, "Không thể xóa tài khoản đang đăng nhập")
    with engine.begin() as c:
        target = c.execute(text("SELECT role FROM app_users WHERE username=:u"), {"u": username}).first()
        if not target:
            raise HTTPException(404, "Không tìm thấy tài khoản")
        if target[0] == "admin" and c.execute(text("SELECT count(*) FROM app_users WHERE role='admin'")).scalar_one() <= 1:
            raise HTTPException(409, "Không thể xóa admin cuối cùng")
        c.execute(text("DELETE FROM app_users WHERE username=:u"), {"u": username})
    audit(user["sub"], "user_delete", username)
    return {"ok": True}


@app.get("/admin/permissions", dependencies=[Depends(authorize("roles:manage"))])
def admin_permissions():
    return ["overview:view", "funnel:view", "funnel:export", "retention:view", "segments:view", "journey:view",
            "alerts:view", "alerts:run", "ai:generate", "ab_brief:generate", "tracking:view", "tracking:manage",
            "users:manage", "roles:manage", "audit:view", "settings:edit", "catalog:view", "catalog:manage",
            "orders:view", "orders:manage", "customers:view", "promotions:view", "promotions:manage",
            "campaigns:recipients:export", "reviews:view", "reviews:manage"]


@app.get("/admin/roles", dependencies=[Depends(authorize("roles:manage"))])
def admin_roles():
    with engine.connect() as c:
        rows = c.execute(text("SELECT name,permissions,system FROM app_roles ORDER BY system DESC,name")).all()
    return [{"name": r[0], "permissions": r[1], "system": r[2]} for r in rows]


@app.post("/admin/roles", dependencies=[Depends(authorize("roles:manage"))])
def admin_create_role(b: AdminRoleCreate, user=Depends(authorize("roles:manage"))):
    name = b.name.strip()
    if not name or len(name) > 48:
        raise HTTPException(422, "Tên vai trò phải có 1-48 ký tự")
    with engine.begin() as c:
        valid = set(admin_permissions())
        if set(b.permissions) - valid:
            raise HTTPException(422, "Danh sách quyền có quyền không hợp lệ")
        if c.execute(text("SELECT 1 FROM app_roles WHERE name=:n"), {"n": name}).first():
            raise HTTPException(409, "Tên vai trò đã tồn tại")
        c.execute(text("INSERT INTO app_roles(name,permissions,system) VALUES (:n,CAST(:p AS jsonb),FALSE)"),
                  {"n": name, "p": json.dumps(b.permissions)})
    audit(user["sub"], "role_create", name)
    return {"name": name, "permissions": b.permissions, "system": False}


@app.patch("/admin/roles/{name}", dependencies=[Depends(authorize("roles:manage"))])
def admin_update_role(name: str, b: AdminRoleCreate, user=Depends(authorize("roles:manage"))):
    with engine.begin() as c:
        row = c.execute(text("SELECT system FROM app_roles WHERE name=:n"), {"n": name}).first()
        if not row:
            raise HTTPException(404, "Không tìm thấy vai trò")
        if row[0]:
            raise HTTPException(409, "Vai trò hệ thống không thể sửa")
        if name != b.name.strip():
            raise HTTPException(422, "Không thể đổi tên vai trò; hãy tạo vai trò mới")
        if set(b.permissions) - set(admin_permissions()):
            raise HTTPException(422, "Danh sách quyền có quyền không hợp lệ")
        c.execute(text("UPDATE app_roles SET permissions=CAST(:p AS jsonb) WHERE name=:n"),
                  {"p": json.dumps(b.permissions), "n": name})
    audit(user["sub"], "role_permissions_update", name)
    return {"name": name, "permissions": b.permissions, "system": False}


@app.delete("/admin/roles/{name}", dependencies=[Depends(authorize("roles:manage"))])
def admin_delete_role(name: str, user=Depends(authorize("roles:manage"))):
    with engine.begin() as c:
        row = c.execute(text("SELECT system FROM app_roles WHERE name=:n"), {"n": name}).first()
        if not row:
            raise HTTPException(404, "Không tìm thấy vai trò")
        if row[0]:
            raise HTTPException(409, "Không thể xóa vai trò hệ thống")
        assigned = c.execute(text("SELECT count(*) FROM app_users WHERE role=:n"), {"n": name}).scalar_one()
        if assigned:
            raise HTTPException(409, "Hãy chuyển tài khoản đang dùng vai trò này trước khi xóa")
        c.execute(text("DELETE FROM app_roles WHERE name=:n"), {"n": name})
    audit(user["sub"], "role_delete", name)
    return {"ok": True}


@app.get("/admin/audit-logs", dependencies=[Depends(authorize("audit:view"))])
def admin_audit_logs(limit: int = 100):
    with engine.connect() as c:
        rows = c.execute(text("SELECT created_at::text,actor,action,target,result,ip FROM audit_logs ORDER BY id DESC LIMIT :n"),
                         {"n": min(max(limit, 1), 500)}).all()
    return [{"created_at": r[0], "actor": r[1], "action": r[2], "target": r[3], "result": r[4], "ip": r[5]} for r in rows]


@app.get("/admin/settings", dependencies=[Depends(authorize("settings:edit"))])
def admin_settings():
    with engine.connect() as c:
        rows = c.execute(text("SELECT key,value FROM app_settings ORDER BY key")).all()
    return {r[0]: r[1] for r in rows}


@app.put("/admin/settings", dependencies=[Depends(authorize("settings:edit"))])
def admin_update_settings(values: dict, user=Depends(authorize("settings:edit"))):
    with engine.begin() as c:
        for key, value in values.items():
            c.execute(text("INSERT INTO app_settings(key,value,updated_at) VALUES (:k,CAST(:v AS jsonb),now()) "
                           "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=now()"),
                      {"k": key, "v": json.dumps(value)})
    audit(user["sub"], "settings_update", ",".join(values.keys()))
    return {"ok": True}


# ---------------- Commerce event tracking ----------------
def _store(events: list[EventIn]) -> int:
    n = 0
    with engine.begin() as c:
        requested_order_ids = {
            str(event.properties.get("order_id", "")).strip()
            for event in events if event.event_name == "purchase"
        }
        requested_order_ids.discard("")
        if requested_order_ids:
            known_order_ids = set(c.execute(text("""SELECT order_id::text FROM commerce.orders
              WHERE order_id::text = ANY(:ids)"""), {"ids": list(requested_order_ids)}).scalars())
            missing_order_count = sum(order_id not in known_order_ids for order_id in requested_order_ids)
            if missing_order_count:
                raise HTTPException(422, detail={
                    "code": "purchase_order_not_found",
                    "message": "Purchase event phải tham chiếu đơn hàng đã tồn tại.",
                    "rejected_orders": missing_order_count,
                })
        for e in events:
            ts = e.ts or datetime.now(timezone.utc)
            c.execute(text("INSERT INTO analytics.identities(anonymous_id) VALUES (:a) ON CONFLICT DO NOTHING"),
                      {"a": str(e.anonymous_id)})
            c.execute(text("""INSERT INTO analytics.sessions(session_id,anonymous_id,started_at,ended_at,device,source)
                VALUES (:s,:a,:ts,:ts,:d,:source) ON CONFLICT(session_id) DO UPDATE SET
                ended_at=GREATEST(analytics.sessions.ended_at,EXCLUDED.ended_at)"""),
                {"s":str(e.session_id),"a":str(e.anonymous_id),"ts":ts,"d":e.device,"source":e.source})
            r = c.execute(text("""INSERT INTO analytics.events
                (event_id,anonymous_id,session_id,event_name,ts,properties,schema_version,received_at)
                VALUES (:id,:a,:s,:n,:ts,CAST(:p AS jsonb),:version,now())
                ON CONFLICT(event_id) DO NOTHING"""),
                {"id":str(e.event_id),"a":str(e.anonymous_id),"s":str(e.session_id),"n":e.event_name,
                 "ts":ts,"p":json.dumps(e.properties),"version":e.schema_version})
            n += r.rowcount
    return n


def write_key(x_write_key: str = Header(...)):
    if x_write_key != WRITE_KEY:
        raise HTTPException(401, "Write key sai")


@app.post("/track", dependencies=[Depends(write_key)])
def track(e: EventIn):
    return {"accepted": _store([e]), "event_id": str(e.event_id)}


@app.post("/track/batch", dependencies=[Depends(write_key)])
def track_batch(events: list[EventIn]):
    if not 0 < len(events) <= 500:
        raise HTTPException(422, "Batch phải có 1-500 event")
    return {"accepted": _store(events), "received": len(events)}


# ---------------- Analytics (RBAC) ----------------
@app.get("/health")
def health():
    return {"ok": True}


@app.get("/health/ready")
def readiness():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Readiness check failed (%s)",type(exc).__name__)
        raise HTTPException(503,"Database chưa sẵn sàng")
    return {"ok":True,"database":"ready"}


@app.get("/analytics/overview", dependencies=[Depends(authorize("overview:view"))])
def overview(days: int = 30):
    return an.overview(days)


@app.get("/analytics/funnel", dependencies=[Depends(authorize("funnel:view"))])
def funnel(days: int = 30, role: str | None = None):
    return an.funnel(days, role)


@app.get("/analytics/retention", dependencies=[Depends(authorize("retention:view"))])
def retention(weeks: int = 8):
    return an.retention(weeks)


@app.get("/analytics/segments", dependencies=[Depends(authorize("segments:view"))])
def segments(mode: str = "rfm"):
    result = an.segments(mode=mode)
    if mode in {"behavior", "lifecycle"}:
        # A daily snapshot is captured on the first analytics read of that day.
        an.capture_behavior_snapshot()
    return result


@app.get("/analytics/segments/history", dependencies=[Depends(authorize("segments:view"))])
def segment_history(days: int = 90):
    return an.behavior_segment_history(days)


@app.get("/analytics/segments/customers/{customer_id}", dependencies=[Depends(authorize("segments:view"))])
def customer_segment_detail(customer_id: UUID):
    for group in an.behavior_segments(include_customers=True):
        customer=next((row for row in group.get("customer_details",[]) if row["customer_id"]==str(customer_id)),None)
        if customer:
            return {"customer_id":customer["customer_id"],"segment":group["segment"],
              "criteria":customer["classification_reason"],"recommended_action":group["recommended_action"],
              "churn_risk_score":customer["churn_risk_score"],
              "purchase_intent_score":customer["purchase_intent_score"],
              "score_factors":customer["score_factors"],"evidence":customer["evidence"],
              "score_type":"heuristic_not_probability"}
    raise HTTPException(404,"Không tìm thấy khách hàng đang hoạt động hoặc chưa được phân nhóm")


@app.post("/analytics/segments/snapshot", dependencies=[Depends(authorize("segments:view"))])
def segment_snapshot(user=Depends(authorize("segments:view"))):
    result = an.capture_behavior_snapshot()
    audit(user["sub"], "segment_snapshot", result["snapshot_date"])
    return result


@app.post("/analytics/segments/campaigns", dependencies=[Depends(authorize("promotions:manage"))])
def create_segment_campaign(body: SegmentCampaignCreate, user=Depends(authorize("promotions:manage"))):
    if body.segment_key not in an.BEHAVIOR_SEGMENTS:
        raise HTTPException(422,"Nhóm hành vi không hợp lệ")
    group=next((g for g in an.behavior_segments(include_customers=True) if g["key"]==body.segment_key),None)
    if not group or not group["customer_details"]:
        raise HTTPException(409,"Nhóm chưa có khách đủ điều kiện để thử nghiệm")
    campaign_id=uuid4()
    assignments=[]
    threshold=int(body.control_share*1_000_000)
    for customer in group["customer_details"]:
        digest=hashlib.sha256(f"{campaign_id}:{customer['customer_id']}".encode()).digest()
        variant="control" if int.from_bytes(digest[:8],"big")%1_000_000<threshold else "treatment"
        assignments.append({"campaign":campaign_id,"customer":customer["customer_id"],
                            "segment":body.segment_key,"variant":variant})
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO analytics.segment_campaigns(campaign_id,name,segment_key,control_share,created_by)
          VALUES (:id,:name,:segment,:share,:actor)"""),
          {"id":campaign_id,"name":body.name.strip(),"segment":body.segment_key,
           "share":body.control_share,"actor":user["sub"]})
        conn.execute(text("""INSERT INTO analytics.segment_campaign_assignments
          (campaign_id,customer_id,segment_key,variant) VALUES (:campaign,:customer,:segment,:variant)"""),assignments)
    control=sum(row["variant"]=="control" for row in assignments)
    audit(user["sub"],"segment_campaign_create",str(campaign_id))
    return {"campaign_id":str(campaign_id),"name":body.name.strip(),"segment_key":body.segment_key,
            "assigned":len(assignments),"control":control,"treatment":len(assignments)-control,
            "next_step":"GET /analytics/segments/campaigns/{campaign_id}/recipients rồi ghi nhận danh sách đã gửi exposure"}


@app.get("/analytics/segments/campaigns/{campaign_id}/recipients",
         dependencies=[Depends(authorize("campaigns:recipients:export"))])
def segment_campaign_recipients(campaign_id: UUID):
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT c.customer_id::text,c.email,c.full_name FROM analytics.segment_campaign_assignments a
          JOIN commerce.customers c USING(customer_id) WHERE a.campaign_id=:id AND a.variant='treatment'
          ORDER BY c.customer_id"""),{"id":campaign_id}).mappings().all()
        exists=conn.execute(text("SELECT 1 FROM analytics.segment_campaigns WHERE campaign_id=:id"),{"id":campaign_id}).first()
    if not exists: raise HTTPException(404,"Không tìm thấy thử nghiệm")
    return {"campaign_id":str(campaign_id),"recipients":[dict(row) for row in rows]}


@app.post("/analytics/segments/campaigns/{campaign_id}/exposure",
          dependencies=[Depends(authorize("promotions:manage"))])
def segment_campaign_exposure(campaign_id: UUID,body: SegmentCampaignExposure,
                              user=Depends(authorize("promotions:manage"))):
    ids=list(dict.fromkeys(str(value) for value in body.customer_ids))
    with engine.begin() as conn:
        campaign=conn.execute(text("SELECT status FROM analytics.segment_campaigns WHERE campaign_id=:id FOR UPDATE"),
                              {"id":campaign_id}).first()
        if not campaign: raise HTTPException(404,"Không tìm thấy thử nghiệm")
        if campaign[0]=="complete": raise HTTPException(409,"Thử nghiệm đã kết thúc")
        if campaign[0]=="assigned":
            conn.execute(text("UPDATE analytics.segment_campaign_assignments SET assigned_at=now() WHERE campaign_id=:id"),
                         {"id":campaign_id})
        result=conn.execute(text("""UPDATE analytics.segment_campaign_assignments SET exposed_at=coalesce(exposed_at,now())
          WHERE campaign_id=:campaign AND variant='treatment' AND customer_id::text=ANY(:ids)"""),
          {"campaign":campaign_id,"ids":ids})
        if result.rowcount!=len(ids): raise HTTPException(422,"Danh sách có khách không thuộc treatment của thử nghiệm này")
        conn.execute(text("UPDATE analytics.segment_campaigns SET status='exposed' WHERE campaign_id=:id"),{"id":campaign_id})
    audit(user["sub"],"segment_campaign_exposure",str(campaign_id))
    return {"campaign_id":str(campaign_id),"exposed_customers":len(ids)}


@app.get("/analytics/segments/campaigns",dependencies=[Depends(authorize("promotions:view"))])
def segment_campaigns():
    return an.segment_campaign_results()


@app.get("/analytics/segments/campaigns/{campaign_id}",dependencies=[Depends(authorize("promotions:view"))])
def segment_campaign(campaign_id: UUID):
    rows=an.segment_campaign_results(str(campaign_id))
    if not rows: raise HTTPException(404,"Không tìm thấy thử nghiệm")
    return rows[0]


@app.get("/analytics/search", dependencies=[Depends(authorize("overview:view"))])
def search_analytics(days: int = 30):
    return an.search_insights(days)


@app.get("/analytics/data-quality", dependencies=[Depends(authorize("tracking:view"))])
def analytics_data_quality():
    return an.tracking_data_quality()


@app.get("/analytics/journey", dependencies=[Depends(authorize("journey:view"))])
def journey(top: int = 25, mode: Literal["pairs", "steps"] = "pairs", depth: int = 5):
    return an.journey(top, mode=mode, depth=depth)


@app.get("/alerts", dependencies=[Depends(authorize("alerts:view"))])
def alerts():
    return an.recent_alerts(20)


@app.post("/alerts/check", dependencies=[Depends(authorize("alerts:run"))])
def alerts_check(user=Depends(authorize("alerts:run"))):
    with engine.connect() as c:
        rows = c.execute(text("SELECT key,value FROM app_settings WHERE key IN ('alert_zscore','alert_drop_pct')")).all()
    settings = {r[0]: r[1] for r in rows}
    z_thr = -abs(float(settings.get("alert_zscore", 2)))
    drop_thr = float(settings.get("alert_drop_pct", 30)) / 100
    result = an.check_alerts(z_thr=z_thr, drop_thr=drop_thr)
    audit(user["sub"], "alert_check", "engagement", f"{len(result)} triggered")
    return {"triggered": result}


# ---------------- Task 5: AI ----------------
AiStep = Literal["view_product", "add_to_cart", "begin_checkout", "purchase"]


def _ai_audit_target(days: int, step: str | None, mde: float, r: dict) -> str:
    # Records which backend produced the text; never the prompt or any key.
    return (f"days={days} step={step or 'auto'} mde={mde:g} backend={r['source']}"
            f" model={r.get('model') or '-'}{' cached' if r.get('cached') else ''}")


@app.get("/ai/insights", dependencies=[Depends(authorize("ai:generate"))])
def ai_insights(days: int = Query(30, ge=1, le=365), step: AiStep | None = None,
                mde: float = Query(ai.DEFAULT_MDE, ge=0.01, le=1.0, description="MDE tương đối, 0.10 = +10%"),
                user=Depends(authorize("ai:generate"))):
    r = ai.generate(days, step, mde)
    audit(user["sub"], "ai_insight", _ai_audit_target(days, step, mde, r))
    return r


@app.post("/ai/ab-brief", dependencies=[Depends(authorize("ab_brief:generate"))])
def ai_brief(days: int = Query(30, ge=1, le=365), step: AiStep | None = None,
             mde: float = Query(ai.DEFAULT_MDE, ge=0.01, le=1.0, description="MDE tương đối, 0.10 = +10%"),
             user=Depends(authorize("ab_brief:generate"))):
    r = ai.generate(days, step, mde)
    audit(user["sub"], "ab_brief_generate", _ai_audit_target(days, step, mde, r))
    return {"source": r["source"], "model": r.get("model"), "cached": r.get("cached", False),
            "bottleneck": r["bottleneck"], "evidence": r.get("evidence"), "ab_brief": r["ab_brief"],
            "data_caveats": r.get("data_caveats", []), "markdown": ai.brief_markdown(r)}


from .store import router as store_router
app.include_router(store_router)
