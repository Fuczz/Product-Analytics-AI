"""Server-rendered Python storefront and commerce admin APIs."""
import hashlib
import hmac
import io
import json
import os
import logging
import re
import secrets
import struct
import threading
import time
import zlib
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit, urlunsplit, parse_qsl
from uuid import UUID, uuid4

import jwt
import httpx
from PIL import Image, UnidentifiedImageError
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import text

from .db import engine
from .embeddings import embed_product_id, embedding_status, rebuild_product_embeddings
from .search import (related_products as get_related_products, search_products as search_catalog,
    parse_commerce_intent, filter_ranked_products)
from .assistant import answer_from_catalog, message_intent
from .multimodal import (embed_image_bytes, image_embedding_status, embed_product_images,
    search_by_image_vector, search_by_text_clip, fuse_product_rankings)
from .schemas import (BannerWrite, BrandWrite, CategoryWrite, CouponWrite, CustomerLogin, CustomerRegister,
                      EventIn, OrderStatusUpdate, ProductImageUrlImport, ProductWrite, ReviewModeration)

def _csrf_cookie_valid(value: str) -> bool:
    nonce, separator, signature = value.partition(".")
    if not separator or not nonce or not signature:
        return False
    expected = hmac.new(SECRET.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


async def _verify_store_csrf(request: Request) -> None:
    if not request.url.path.startswith("/shop") or request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    cookie_token = request.cookies.get("shop_csrf", "")
    form = await request.form()
    submitted_token = str(form.get("csrf_token", ""))
    if not _csrf_cookie_valid(cookie_token) or not hmac.compare_digest(submitted_token, cookie_token):
        raise HTTPException(403, "Phiên biểu mẫu không hợp lệ hoặc đã hết hạn. Vui lòng tải lại trang và thử lại.")


router = APIRouter(dependencies=[Depends(_verify_store_csrf)])
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
SECRET = __import__("os").getenv("JWT_SECRET", "dev-secret-change-me")
COOKIE_SECURE = __import__("os").getenv("COOKIE_SECURE", "false").lower() == "true"
COOKIE_AGE = 60 * 60 * 24 * 14


def _secure_cookie(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    return COOKIE_SECURE or forwarded_proto == "https" or request.url.scheme == "https"
ORDER_STATES = {"pending", "confirmed", "shipped", "completed", "cancelled"}
PAYMENT_STATES = {"pending", "paid", "failed", "refunded"}
ORDER_LABELS = {"pending":"Chờ xác nhận", "confirmed":"Đã xác nhận", "shipped":"Đang giao",
                "completed":"Đã hoàn tất", "cancelled":"Đã hủy"}
PAYMENT_LABELS = {"pending":"Chưa thanh toán", "paid":"Đã thanh toán", "failed":"Thanh toán lỗi", "refunded":"Đã hoàn tiền"}
_suggest_lock=threading.Lock()
_suggest_requests:dict[str,deque[float]]=defaultdict(deque)
LOGIN_EMAIL_FAILURE_LIMIT = 5
LOGIN_IP_FAILURE_LIMIT = 20
LOGIN_WINDOW_MINUTES = 15
REGISTER_IP_ATTEMPT_LIMIT = 5
REGISTER_WINDOW_MINUTES = 60


def _auth_key(value: str) -> str:
    return hmac.new(SECRET.encode(), value.strip().lower().encode(), hashlib.sha256).hexdigest()


def _auth_ip(request: Request) -> str:
    return _auth_key(request.client.host if request.client else "unknown")


def _auth_rate_limited(conn, action: str, email_key: str, ip_key: str) -> bool:
    for lock_key in sorted((f"buyer-auth:{action}:email:{email_key}",f"buyer-auth:{action}:ip:{ip_key}")):
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{"key":lock_key})
    if action == "login":
        email_failures = conn.execute(text("""SELECT count(*) FROM commerce.buyer_auth_attempts
          WHERE action='login' AND email_key=:email AND NOT succeeded
          AND occurred_at >= now()-make_interval(mins => :window)"""),
          {"email":email_key,"window":LOGIN_WINDOW_MINUTES}).scalar_one()
        ip_failures = conn.execute(text("""SELECT count(*) FROM commerce.buyer_auth_attempts
          WHERE action='login' AND ip_key=:ip AND NOT succeeded
          AND occurred_at >= now()-make_interval(mins => :window)"""),
          {"ip":ip_key,"window":LOGIN_WINDOW_MINUTES}).scalar_one()
        return email_failures >= LOGIN_EMAIL_FAILURE_LIMIT or ip_failures >= LOGIN_IP_FAILURE_LIMIT
    attempts = conn.execute(text("""SELECT count(*) FROM commerce.buyer_auth_attempts
      WHERE action='register' AND ip_key=:ip AND occurred_at >= now()-make_interval(mins => :window)"""),
      {"ip":ip_key,"window":REGISTER_WINDOW_MINUTES}).scalar_one()
    return attempts >= REGISTER_IP_ATTEMPT_LIMIT


def _record_auth_attempt(conn, action: str, email_key: str, ip_key: str, succeeded: bool) -> None:
    conn.execute(text("""INSERT INTO commerce.buyer_auth_attempts(action,email_key,ip_key,succeeded)
      VALUES (:action,:email,:ip,:succeeded)"""),
      {"action":action,"email":email_key,"ip":ip_key,"succeeded":succeeded})
    if secrets.randbelow(100) == 0:
        conn.execute(text("DELETE FROM commerce.buyer_auth_attempts WHERE occurred_at < now()-interval '2 days'"))


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"pbkdf2_sha256${salt.hex()}${derived.hex()}"


def _password_ok(password: str, stored: str) -> bool:
    try:
        algorithm, salt, expected = stored.split("$")
        return algorithm == "pbkdf2_sha256" and hmac.compare_digest(
            _password_hash(password, bytes.fromhex(salt)).split("$")[2], expected)
    except (ValueError, TypeError):
        return False


def _buyer_id(request: Request) -> str | None:
    token = request.cookies.get("buyer_token")
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        if payload.get("scope") != "buyer":
            return None
        return str(UUID(payload["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


def _staff_identity(request: Request) -> tuple[str, str] | None:
    token = request.cookies.get("analytics_staff_session")
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET, algorithms=["HS256"])
        if payload.get("scope") != "staff":
            return None
        username = str(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError, TypeError):
        return None
    with engine.connect() as conn:
        row = conn.execute(text("""SELECT u.role,u.active FROM app_users u
          JOIN app_roles r ON r.name=u.role WHERE u.username=:u"""), {"u": username}).first()
    if not row or not row[1]:
        return None
    return username, row[0]


def _visitor(request: Request) -> tuple[str, str]:
    cached = getattr(request.state, "shop_visitor_pair", None)
    if cached:
        return cached
    try:
        anonymous_id = str(UUID(request.cookies.get("shop_visitor", "")))
    except ValueError:
        anonymous_id = str(uuid4())
    try:
        session_id = str(UUID(request.cookies.get("shop_session", "")))
    except ValueError:
        session_id = str(uuid4())
    request.state.shop_visitor_pair = (anonymous_id, session_id)
    return anonymous_id, session_id


def _track(anonymous_id: str, session_id: str, event_name: str,
           customer_id: str | None = None, properties: dict | None = None) -> None:
    now = datetime.now(timezone.utc)
    properties=properties or {}
    with engine.begin() as conn:
        if event_name == "purchase":
            order_id=str(properties.get("order_id","")).strip()
            exists=bool(order_id and conn.execute(text(
              "SELECT 1 FROM commerce.orders WHERE order_id::text=:id AND status<>'cancelled'"),{"id":order_id}).first())
            if not exists:
                logging.getLogger("moc_market").warning("Skipped purchase analytics event without a valid commerce order")
                return
        if event_name == "search" and not str(properties.get("query","")).strip():
            logging.getLogger("moc_market").warning("Skipped search analytics event without a query")
            return
        conn.execute(text("""INSERT INTO analytics.identities(anonymous_id,customer_id,linked_at)
          VALUES (:a,:c,CASE WHEN :c IS NULL THEN NULL ELSE now() END)
          ON CONFLICT(anonymous_id) DO UPDATE SET customer_id=coalesce(EXCLUDED.customer_id,analytics.identities.customer_id),
          linked_at=CASE WHEN EXCLUDED.customer_id IS NULL THEN analytics.identities.linked_at ELSE now() END"""),
          {"a":anonymous_id,"c":customer_id})
        conn.execute(text("""INSERT INTO analytics.sessions(session_id,anonymous_id,customer_id,started_at,ended_at)
          VALUES (:s,:a,:c,:t,:t) ON CONFLICT(session_id) DO UPDATE SET
          ended_at=GREATEST(analytics.sessions.ended_at,EXCLUDED.ended_at),
          customer_id=coalesce(EXCLUDED.customer_id,analytics.sessions.customer_id)"""),
          {"s":session_id,"a":anonymous_id,"c":customer_id,"t":now})
        conn.execute(text("""INSERT INTO analytics.events(event_id,anonymous_id,customer_id,session_id,event_name,ts,properties)
          VALUES (:id,:a,:c,:s,:n,:t,CAST(:p AS jsonb)) ON CONFLICT(event_id) DO NOTHING"""),
          {"id":str(uuid4()),"a":anonymous_id,"c":customer_id,"s":session_id,"n":event_name,
           "t":now,"p":json.dumps(properties)})


def _page(request: Request, template: str, context: dict | None = None, status_code: int = 200) -> HTMLResponse:
    anonymous_id, session_id = _visitor(request)
    customer_id = _buyer_id(request)
    if template == "home.html":
        _track(anonymous_id, session_id, "page_view", customer_id, {"page":"storefront"})
    page_context = context or {}
    layout_categories = page_context.get("categories")
    if layout_categories is None:
        with engine.connect() as conn:
            layout_categories = conn.execute(text("SELECT name,slug,description FROM commerce.categories WHERE active ORDER BY name LIMIT 12")).mappings().all()
    csrf_token = request.cookies.get("shop_csrf", "")
    if not _csrf_cookie_valid(csrf_token):
        nonce = secrets.token_urlsafe(32)
        signature = hmac.new(SECRET.encode(), nonce.encode(), hashlib.sha256).hexdigest()
        csrf_token = f"{nonce}.{signature}"
    admin_portal_url = ""
    if _staff_identity(request):
        if (request.url.hostname or "").endswith(".trycloudflare.com"):
            admin_portal_url = "/"
        else:
            admin_portal_url = os.getenv("ADMIN_PORTAL_URL", "").strip()
        if not admin_portal_url and request.url.hostname in {"localhost", "127.0.0.1"}:
            admin_portal_url = "http://localhost:8501/login"
        if admin_portal_url and not admin_portal_url.endswith("/login"):
            admin_portal_url = admin_portal_url.rstrip("/") + "/login"
    response = templates.TemplateResponse(request, template, {"request":request,"customer_id":customer_id,
      "admin_portal_url":admin_portal_url,"cart_count":_cart_count(request),
      "layout_categories":layout_categories,"csrf_token":csrf_token, **page_context}, status_code=status_code)
    response.set_cookie("shop_visitor",anonymous_id,max_age=COOKIE_AGE,samesite="lax",httponly=False,secure=_secure_cookie(request))
    response.set_cookie("shop_session",session_id,max_age=1800,samesite="lax",httponly=True,secure=_secure_cookie(request))
    response.set_cookie("shop_csrf",csrf_token,max_age=COOKIE_AGE,samesite="lax",httponly=True,secure=_secure_cookie(request),path="/shop")
    return response


POLICY_PAGES = {
    "shipping": {"title":"Chính sách vận chuyển", "intro":"Mộc Market giao hàng trên toàn quốc và cập nhật tình trạng đơn qua trang đơn hàng.", "sections":[("Phạm vi giao hàng", "Chúng tôi tiếp nhận đơn tại các tỉnh, thành trên toàn quốc. Địa chỉ giao hàng được xác nhận khi đặt đơn."), ("Phí và thời gian", "Đơn từ 500.000 ₫ được miễn phí vận chuyển theo thông tin tại cửa hàng. Thời gian thực tế phụ thuộc địa chỉ và đơn vị giao nhận."), ("Nhận hàng", "Vui lòng kiểm tra tình trạng kiện hàng khi nhận và liên hệ Mộc nếu có vấn đề.")]},
    "returns": {"title":"Đổi trả & hoàn tiền", "intro":"Bạn có thể yêu cầu hỗ trợ đổi trả trong vòng 7 ngày kể từ khi nhận sản phẩm.", "sections":[("Điều kiện", "Sản phẩm cần còn nguyên trạng, phụ kiện và bao bì đi kèm. Một số sản phẩm đã qua sử dụng hoặc hư hỏng do bảo quản không đúng cách có thể không đủ điều kiện."), ("Cách gửi yêu cầu", "Liên hệ hello@mocmarket.example, cung cấp mã đơn hàng, sản phẩm cần hỗ trợ và mô tả tình trạng."), ("Hoàn tiền", "Sau khi xác nhận tình trạng hàng trả, Mộc sẽ thông báo phương thức và thời gian xử lý phù hợp.")]},
    "warranty": {"title":"Bảo hành sản phẩm", "intro":"Mộc hỗ trợ tiếp nhận các vấn đề về chất lượng sản phẩm trong thời hạn bảo hành áp dụng.", "sections":[("Phạm vi", "Điều kiện bảo hành tùy theo từng sản phẩm và thông tin từ nhà sản xuất. Hư hỏng do sử dụng sai hướng dẫn có thể không thuộc phạm vi."), ("Yêu cầu hỗ trợ", "Gửi mã đơn hàng, tên sản phẩm và hình ảnh tình trạng tới hello@mocmarket.example để được hướng dẫn."), ("Xử lý", "Đội ngũ hỗ trợ sẽ xác minh và thông báo phương án sửa chữa, đổi sản phẩm hoặc giải pháp phù hợp.")]},
    "privacy": {"title":"Chính sách bảo mật", "intro":"Mộc Market sử dụng thông tin cần thiết để xử lý đơn hàng, chăm sóc khách hàng và cải thiện trải nghiệm mua sắm.", "sections":[("Thông tin thu thập", "Thông tin tài khoản, liên hệ, giao nhận và sự kiện tương tác trên cửa hàng có thể được lưu để cung cấp dịch vụ."), ("Sử dụng và bảo vệ", "Thông tin được dùng cho hoạt động bán hàng, hỗ trợ và phân tích tổng hợp. Chúng tôi áp dụng biện pháp phù hợp để hạn chế truy cập trái phép."), ("Liên hệ", "Để yêu cầu hỗ trợ về dữ liệu cá nhân, vui lòng liên hệ hello@mocmarket.example.")]},
}


def _cart_count(request: Request) -> int:
    key = "customer:" + _buyer_id(request) if _buyer_id(request) else "anon:" + _visitor(request)[0]
    with engine.connect() as conn:
        return int(conn.execute(text("""SELECT coalesce(sum(i.quantity),0) FROM commerce.carts c
          JOIN commerce.cart_items i USING(cart_id) WHERE c.owner_key=:key"""),{"key":key}).scalar_one())


def _cart_key(request: Request) -> tuple[str, str | None]:
    customer = _buyer_id(request)
    anonymous, _ = _visitor(request)
    return ("customer:"+customer,customer) if customer else ("anon:"+anonymous,None)


def _cart_items(conn, owner_key: str):
    return conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.price,p.stock,p.image_url,
      p.active,i.quantity,p.price*i.quantity AS line_total
      FROM commerce.carts c JOIN commerce.cart_items i USING(cart_id)
      JOIN commerce.products p USING(product_id) WHERE c.owner_key=:owner ORDER BY p.name"""),
      {"owner":owner_key}).mappings().all()


def _cart_totals(items):
    subtotal = sum((Decimal(str(item["price"])) * item["quantity"] for item in items), Decimal("0.00"))
    unavailable = any(not item["active"] or item["quantity"] > min(item["stock"],99) for item in items)
    return subtotal, unavailable


def _checkout_context(owner_key: str, customer_id: str, **form_values):
    with engine.connect() as conn:
        profile = conn.execute(text("SELECT full_name,email,phone FROM commerce.customers WHERE customer_id=:id AND active"),
                               {"id":customer_id}).mappings().first()
        items = _cart_items(conn, owner_key)
    subtotal, unavailable = _cart_totals(items)
    return {"profile":profile,"items":items,"subtotal":subtotal,"shipping":Decimal("0.00"),
            "discount":Decimal("0.00"),"total":subtotal,"error":None,"blocked":unavailable,
            "vnpay_enabled":_vnpay_configured(),"momo_enabled":_momo_configured(),**form_values}


def _vnpay_configured() -> bool:
    return bool(os.getenv("VNPAY_TMN_CODE") and os.getenv("VNPAY_HASH_SECRET") and os.getenv("VNPAY_RETURN_URL"))


def _momo_configured() -> bool:
    return all(os.getenv(key, "").strip() for key in (
        "MOMO_PARTNER_CODE", "MOMO_ACCESS_KEY", "MOMO_SECRET_KEY", "MOMO_REDIRECT_URL", "MOMO_IPN_URL"))


def _coupon_quote(conn, code: str, subtotal: Decimal, lock: bool = False):
    code = (code or "").strip().upper()[:64]
    if not code:
        return None, Decimal("0.00")
    suffix = " FOR UPDATE" if lock else ""
    coupon = conn.execute(text("""SELECT coupon_id::text,code,discount_type,discount_value,minimum_subtotal,
      max_discount,usage_limit,used_count FROM commerce.coupons
      WHERE upper(code)=:code AND active AND (starts_at IS NULL OR starts_at<=now())
      AND (ends_at IS NULL OR ends_at>now())""" + suffix), {"code":code}).mappings().first()
    if not coupon:
        raise HTTPException(422, "Mã ưu đãi không hợp lệ hoặc đã hết hạn.")
    if subtotal < Decimal(str(coupon["minimum_subtotal"])):
        raise HTTPException(422, "Đơn hàng chưa đạt giá trị tối thiểu của mã ưu đãi.")
    if coupon["usage_limit"] is not None and coupon["used_count"] >= coupon["usage_limit"]:
        raise HTTPException(422, "Mã ưu đãi đã hết lượt sử dụng.")
    if coupon["discount_type"] == "percent":
        discount = subtotal * Decimal(str(coupon["discount_value"])) / Decimal("100")
        if coupon["max_discount"] is not None:
            discount = min(discount, Decimal(str(coupon["max_discount"])))
    else:
        discount = Decimal(str(coupon["discount_value"]))
    # The shop prices in whole VND; round percentage discounts to the nearest đồng.
    discount = min(subtotal, discount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return coupon, discount


def _vnpay_signature(params: dict[str, str], secret: str) -> str:
    data = urlencode(sorted(params.items()), quote_via=quote, safe="")
    return hmac.new(secret.encode(), data.encode(), hashlib.sha512).hexdigest()


def _momo_signature_fields(fields: dict[str, object], secret: str, access_key: str) -> str:
    """MoMo v2 signatures use the exact alphabetical key=value representation."""
    values = {key: str(value) for key, value in fields.items()}
    values["accessKey"] = access_key
    data = "&".join(f"{key}={values[key]}" for key in sorted(values))
    return hmac.new(secret.encode(), data.encode(), hashlib.sha256).hexdigest()


def _momo_result_signature(params: dict[str, object]) -> str:
    # MoMo's wallet callback signs this ordered field set, including empty values.
    keys = ("amount", "callbackToken", "extraData", "message", "orderId", "orderInfo",
            "orderType", "partnerClientId", "partnerCode", "payType", "requestId",
            "responseTime", "resultCode", "transId")
    fields = {key: params.get(key, "") for key in keys}
    if "partnerClientId" not in params and "partnerClientid" in params:
        fields["partnerClientId"] = params.get("partnerClientid", "")
    return _momo_signature_fields(fields, os.environ["MOMO_SECRET_KEY"], os.environ["MOMO_ACCESS_KEY"])


def _momo_payment_url(order_id: str, request_id: str, amount: Decimal) -> str:
    amount_vnd = int(amount)
    fields = {"amount": str(amount_vnd), "extraData": "",
      "ipnUrl": os.environ["MOMO_IPN_URL"], "orderId": order_id,
      "orderInfo": f"Thanh toan don hang {order_id[:8]}",
      "partnerCode": os.environ["MOMO_PARTNER_CODE"],
      "redirectUrl": os.environ["MOMO_REDIRECT_URL"], "requestId": request_id,
      "requestType": "captureWallet"}
    payload = {**fields, "partnerName": "Moc Market", "storeId": "MocMarket",
      "autoCapture": True, "lang": "vi",
      "signature": _momo_signature_fields(fields, os.environ["MOMO_SECRET_KEY"], os.environ["MOMO_ACCESS_KEY"])}
    endpoint = os.getenv("MOMO_API_URL", "https://test-payment.momo.vn/v2/gateway/api/create").strip()
    parsed_endpoint = urlsplit(endpoint)
    if parsed_endpoint.scheme != "https" or parsed_endpoint.hostname not in {"test-payment.momo.vn", "payment.momo.vn"}:
        raise HTTPException(503, "Endpoint MoMo phải là endpoint HTTPS chính thức.")
    try:
        response = httpx.post(endpoint, json=payload, timeout=httpx.Timeout(20.0, connect=5.0))
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logging.getLogger("moc_market").exception("MoMo payment URL request failed")
        raise HTTPException(502, "Chưa tạo được phiên thanh toán MoMo. Hãy thử lại sau.") from exc
    if (not isinstance(result, dict) or str(result.get("resultCode")) != "0"
        or result.get("partnerCode") != fields["partnerCode"]
        or result.get("orderId") != order_id or result.get("requestId") != request_id
        or str(result.get("amount")) != str(amount_vnd)):
        logging.getLogger("moc_market").warning("MoMo rejected payment creation (resultCode=%s)",
                                                result.get("resultCode") if isinstance(result, dict) else "invalid")
        raise HTTPException(502, "MoMo chưa chấp nhận yêu cầu thanh toán. Hãy kiểm tra cấu hình sandbox.")
    pay_url = result.get("payUrl", "")
    parsed_pay_url = urlsplit(pay_url)
    if parsed_pay_url.scheme != "https" or parsed_pay_url.hostname not in {"test-payment.momo.vn", "payment.momo.vn"}:
        raise HTTPException(502, "MoMo trả về địa chỉ thanh toán không hợp lệ.")
    return pay_url


def _vnpay_payment_url(order_id: str, txn_ref: str, amount: Decimal, request: Request) -> str:
    from datetime import datetime
    now = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=7)))
    params = {"vnp_Version":"2.1.0", "vnp_Command":"pay", "vnp_TmnCode":os.environ["VNPAY_TMN_CODE"],
      "vnp_Amount":str(int(amount * 100)), "vnp_CurrCode":"VND", "vnp_TxnRef":txn_ref,
      "vnp_OrderInfo":f"Thanh toan don hang {order_id[:8]}", "vnp_OrderType":"other",
      "vnp_Locale":"vn", "vnp_ReturnUrl":os.environ["VNPAY_RETURN_URL"],
      "vnp_IpAddr":(request.client.host if request.client else "127.0.0.1"),
      "vnp_CreateDate":now.strftime("%Y%m%d%H%M%S")}
    params["vnp_SecureHash"] = _vnpay_signature(params, os.environ["VNPAY_HASH_SECRET"])
    endpoint = os.getenv("VNPAY_PAYMENT_URL", "https://sandbox.vnpayment.vn/paymentv2/vpcpay.html")
    return endpoint + "?" + urlencode(sorted(params.items()), quote_via=quote, safe="")


def _release_coupon(conn, order_id: str) -> None:
    row = conn.execute(text("""SELECT coupon_id::text,coupon_released FROM commerce.orders
      WHERE order_id=:id FOR UPDATE"""), {"id":order_id}).first()
    if row and row[0] and not row[1]:
        conn.execute(text("UPDATE commerce.coupons SET used_count=GREATEST(used_count-1,0),updated_at=now() WHERE coupon_id=:id"),
                     {"id":row[0]})
        conn.execute(text("UPDATE commerce.orders SET coupon_released=TRUE WHERE order_id=:id"), {"id":order_id})


def _settle_vnpay(params: dict[str, str]) -> tuple[bool, str]:
    secret = os.getenv("VNPAY_HASH_SECRET", "")
    if not secret or not _vnpay_configured(): return False, "99"
    supplied = params.get("vnp_SecureHash", "")
    signed = {k:v for k,v in params.items() if k not in {"vnp_SecureHash", "vnp_SecureHashType"}}
    if not supplied or not hmac.compare_digest(_vnpay_signature(signed, secret), supplied.lower()):
        return False, "97"
    if params.get("vnp_TmnCode") != os.getenv("VNPAY_TMN_CODE"): return False, "97"
    purchase_details = None
    try:
        with engine.begin() as conn:
            payment = conn.execute(text("""SELECT p.payment_id::text,p.order_id::text,p.amount,o.total,o.status,o.payment_status,
              o.customer_id::text,o.analytics_anon_id::text,o.analytics_session_id::text
              FROM commerce.payments p JOIN commerce.orders o USING(order_id)
              WHERE p.provider='vnpay' AND p.provider_reference=:ref FOR UPDATE OF p,o"""),
              {"ref":params.get("vnp_TxnRef","")}).first()
            if not payment: return False, "01"
            if int(params.get("vnp_Amount", "-1")) != int(Decimal(str(payment[2]))*100) or Decimal(str(payment[2])) != Decimal(str(payment[3])):
                return False, "04"
            success = params.get("vnp_ResponseCode") == "00" and params.get("vnp_TransactionStatus") == "00"
            if payment[5] == "paid": return True, "02"
            if payment[4] == "cancelled":
                if success:
                    # A valid, late success can arrive after a buyer/staff cancellation.
                    # Preserve the captured payment for reconciliation; never restock twice.
                    conn.execute(text("UPDATE commerce.orders SET payment_status='paid',updated_at=now() WHERE order_id=:id"), {"id":payment[1]})
                    conn.execute(text("UPDATE commerce.payments SET status='paid' WHERE payment_id=:id"), {"id":payment[0]})
                    conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
                      VALUES (:id,'cancelled','cancelled','system','vnpay','VNPay xác nhận tiền sau khi đơn đã hủy; cần đối soát hoàn tiền')"""), {"id":payment[1]})
                    return True, "00"
                return True, "02"
            if success:
                conn.execute(text("UPDATE commerce.orders SET payment_status='paid',updated_at=now() WHERE order_id=:id"), {"id":payment[1]})
                conn.execute(text("UPDATE commerce.payments SET status='paid' WHERE payment_id=:id"), {"id":payment[0]})
                purchase_details=conn.execute(text("""UPDATE commerce.orders SET purchase_event_emitted=TRUE
                  WHERE order_id=:id AND NOT purchase_event_emitted
                  RETURNING customer_id::text,analytics_anon_id::text,analytics_session_id::text,total"""),
                  {"id":payment[1]}).mappings().first()
            else:
                conn.execute(text("""UPDATE commerce.orders SET status='cancelled',payment_status='failed',updated_at=now()
                  WHERE order_id=:id"""), {"id":payment[1]})
                conn.execute(text("UPDATE commerce.payments SET status='failed' WHERE payment_id=:id"), {"id":payment[0]})
                conn.execute(text("""UPDATE commerce.products p SET stock=p.stock+i.quantity,updated_at=now()
                  FROM commerce.order_items i WHERE i.order_id=:id AND i.product_id=p.product_id"""), {"id":payment[1]})
                _release_coupon(conn, payment[1])
                conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
                  VALUES (:id,'pending','cancelled','system','vnpay','Thanh toán VNPay không thành công')"""), {"id":payment[1]})
        if purchase_details:
            _track(purchase_details["analytics_anon_id"] or str(uuid4()),
              purchase_details["analytics_session_id"] or str(uuid4()),"purchase",purchase_details["customer_id"],
              {"order_id":payment[1],"value":float(purchase_details["total"]),"currency":"VND"})
        return True, "00"
    except Exception:
        logging.getLogger("moc_market").exception("VNPay settlement failed")
        return False, "99"


def _settle_momo(params: dict[str, object]) -> tuple[bool, str]:
    if not _momo_configured():
        return False, "99"
    supplied = str(params.get("signature", ""))
    if not supplied or not hmac.compare_digest(_momo_result_signature(params), supplied.lower()):
        return False, "97"
    if str(params.get("partnerCode", "")) != os.getenv("MOMO_PARTNER_CODE"):
        return False, "97"
    purchase_details = None
    try:
        with engine.begin() as conn:
            payment = conn.execute(text("""SELECT p.payment_id::text,p.order_id::text,p.amount,o.total,o.status,
              o.payment_status,o.analytics_anon_id::text,o.analytics_session_id::text
              FROM commerce.payments p JOIN commerce.orders o USING(order_id)
              WHERE p.provider='momo' AND p.provider_reference=:request_id AND o.order_id=:order_id
              FOR UPDATE OF p,o"""),
              {"request_id":str(params.get("requestId", "")),"order_id":str(params.get("orderId", ""))}).first()
            if not payment:
                return False, "01"
            try:
                callback_amount = int(str(params.get("amount", "")))
                expected_amount = int(Decimal(str(payment[2])))
            except (ValueError, TypeError):
                return False, "04"
            if callback_amount != expected_amount or Decimal(str(payment[2])) != Decimal(str(payment[3])):
                return False, "04"
            try:
                result_code = int(str(params.get("resultCode", "-1")))
            except ValueError:
                return False, "97"
            if payment[5] == "paid":
                return True, "02"
            success = result_code == 0
            if payment[4] == "cancelled":
                if success:
                    # A valid late success must be retained for reconciliation, not silently discarded.
                    conn.execute(text("UPDATE commerce.orders SET payment_status='paid',updated_at=now() WHERE order_id=:id"), {"id":payment[1]})
                    conn.execute(text("UPDATE commerce.payments SET status='paid' WHERE payment_id=:id"), {"id":payment[0]})
                    conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
                      VALUES (:id,'cancelled','cancelled','system','momo','MoMo xác nhận tiền sau khi đơn đã hủy; cần đối soát hoàn tiền')"""), {"id":payment[1]})
                return True, "02"
            if success:
                conn.execute(text("UPDATE commerce.orders SET payment_status='paid',updated_at=now() WHERE order_id=:id"), {"id":payment[1]})
                conn.execute(text("UPDATE commerce.payments SET status='paid' WHERE payment_id=:id"), {"id":payment[0]})
                purchase_details = conn.execute(text("""UPDATE commerce.orders SET purchase_event_emitted=TRUE
                  WHERE order_id=:id AND NOT purchase_event_emitted
                  RETURNING customer_id::text,analytics_anon_id::text,analytics_session_id::text,total"""),
                  {"id":payment[1]}).mappings().first()
            else:
                conn.execute(text("""UPDATE commerce.orders SET status='cancelled',payment_status='failed',updated_at=now()
                  WHERE order_id=:id"""), {"id":payment[1]})
                conn.execute(text("UPDATE commerce.payments SET status='failed' WHERE payment_id=:id"), {"id":payment[0]})
                conn.execute(text("""UPDATE commerce.products p SET stock=p.stock+i.quantity,updated_at=now()
                  FROM commerce.order_items i WHERE i.order_id=:id AND i.product_id=p.product_id"""), {"id":payment[1]})
                _release_coupon(conn, payment[1])
                conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
                  VALUES (:id,'pending','cancelled','system','momo','Thanh toán MoMo không thành công')"""), {"id":payment[1]})
        if purchase_details:
            _track(purchase_details["analytics_anon_id"] or str(uuid4()),
              purchase_details["analytics_session_id"] or str(uuid4()),"purchase",purchase_details["customer_id"],
              {"order_id":payment[1],"value":float(purchase_details["total"]),"currency":"VND"})
        return True, "00" if success else "02"
    except Exception:
        logging.getLogger("moc_market").exception("MoMo settlement failed")
        return False, "99"


def _restore_failed_momo_order(order_id: str, owner_key: str) -> None:
    """Restore stock, coupon use, and cart when creating the gateway session fails."""
    with engine.begin() as conn:
        order = conn.execute(text("""SELECT customer_id::text,status,payment_status,coupon_id::text
          FROM commerce.orders WHERE order_id=:id FOR UPDATE"""), {"id":order_id}).first()
        if not order or order[1] != "pending" or order[2] != "pending":
            return
        conn.execute(text("""UPDATE commerce.products p SET stock=p.stock+i.quantity,updated_at=now()
          FROM commerce.order_items i WHERE i.order_id=:id AND i.product_id=p.product_id"""), {"id":order_id})
        conn.execute(text("""INSERT INTO commerce.carts(cart_id,owner_key,customer_id) VALUES (:id,:owner,:customer)
          ON CONFLICT(owner_key) DO NOTHING"""), {"id":str(uuid4()),"owner":owner_key,"customer":order[0]})
        conn.execute(text("""INSERT INTO commerce.cart_items(cart_id,product_id,quantity)
          SELECT c.cart_id,i.product_id,i.quantity FROM commerce.carts c CROSS JOIN commerce.order_items i
          WHERE c.owner_key=:owner AND i.order_id=:id AND i.product_id IS NOT NULL
          ON CONFLICT(cart_id,product_id) DO UPDATE SET quantity=commerce.cart_items.quantity+EXCLUDED.quantity"""),
          {"owner":owner_key,"id":order_id})
        conn.execute(text("UPDATE commerce.orders SET status='cancelled',payment_status='failed',updated_at=now() WHERE order_id=:id"), {"id":order_id})
        conn.execute(text("UPDATE commerce.payments SET status='failed' WHERE order_id=:id AND provider='momo'"), {"id":order_id})
        _release_coupon(conn, order_id)
        conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
          VALUES (:id,'pending','cancelled','system','momo','Không tạo được phiên thanh toán; hàng đã về giỏ')"""), {"id":order_id})


def _get_cart(conn, owner_key: str, customer_id: str | None, create: bool = True) -> str | None:
    if create:
        conn.execute(text("""INSERT INTO commerce.carts(cart_id,owner_key,customer_id) VALUES (:id,:k,:c)
          ON CONFLICT(owner_key) DO NOTHING"""),{"id":str(uuid4()),"k":owner_key,"c":customer_id})
    row = conn.execute(text("SELECT cart_id FROM commerce.carts WHERE owner_key=:k"),{"k":owner_key}).first()
    return str(row[0]) if row else None


def _merge_cart(conn, anonymous_id: str, customer_id: str) -> None:
    anon_key, customer_key = "anon:"+anonymous_id,"customer:"+customer_id
    anon = conn.execute(text("SELECT cart_id FROM commerce.carts WHERE owner_key=:k FOR UPDATE"),{"k":anon_key}).first()
    if not anon:
        return
    dest = conn.execute(text("SELECT cart_id FROM commerce.carts WHERE owner_key=:k FOR UPDATE"),{"k":customer_key}).first()
    if not dest:
        conn.execute(text("UPDATE commerce.carts SET owner_key=:to,customer_id=:c WHERE cart_id=:id"),
          {"to":customer_key,"c":customer_id,"id":anon[0]})
        return
    conn.execute(text("""INSERT INTO commerce.cart_items(cart_id,product_id,quantity)
      SELECT :dest,product_id,quantity FROM commerce.cart_items WHERE cart_id=:src
      ON CONFLICT(cart_id,product_id) DO UPDATE SET quantity=commerce.cart_items.quantity+EXCLUDED.quantity"""),
      {"dest":dest[0],"src":anon[0]})
    conn.execute(text("DELETE FROM commerce.carts WHERE cart_id=:id"),{"id":anon[0]})


@router.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/shop", status_code=302)


@router.get("/shop", response_class=HTMLResponse, include_in_schema=False)
@router.get("/shop/search", response_class=HTMLResponse, include_in_schema=False)
def shop_home(request: Request, category: str | None = None, q: str | None = None,
              brand: str | None = None, sort: str | None = None, page: int = 1,
              mode: str = "hybrid"):
    page_size = 24
    sort_options = {
        "newest": "p.created_at DESC, p.product_id",
        "popular": "p.sold_count DESC, p.created_at DESC, p.product_id",
        "rating": "p.rating_avg DESC, p.rating_count DESC, p.product_id",
        "price_asc": "p.price ASC, p.product_id",
        "price_desc": "p.price DESC, p.product_id",
    }
    sort = sort or ("relevance" if q else "newest")
    sort = sort if sort in sort_options or sort == "relevance" else ("relevance" if q else "newest")
    q = q.strip()[:120] if q and q.strip() else None
    category = category.strip()[:100] if category and category.strip() else None
    brand = brand.strip()[:100] if brand and brand.strip() else None
    search_query, intent_filters = parse_commerce_intent(q) if q else (None,{})
    with engine.connect() as conn:
        categories = conn.execute(text("SELECT category_id,name,slug,parent_id,icon,sort_order FROM commerce.categories WHERE active ORDER BY sort_order,name")).mappings().all()
        brands = conn.execute(text("SELECT name,slug FROM commerce.brands ORDER BY name")).mappings().all()
        filters = {**intent_filters,"category":category or intent_filters.get("category"),"q":search_query,
                   "brand":brand or intent_filters.get("brand")}
        if q:
            search_result=search_catalog(search_query,filters,sort,page,page_size,mode=mode)
            total=search_result.total
            page=search_result.page
            products=search_result.products
            effective_search_mode=search_result.mode
            search_used_fallback=search_result.used_fallback
        else:
            total = int(conn.execute(text("""SELECT count(*) FROM commerce.products p
          LEFT JOIN commerce.categories c USING(category_id) LEFT JOIN commerce.brands b USING(brand_id)
          WHERE p.active AND (:category IS NULL OR EXISTS (
            SELECT 1 FROM commerce.categories selected WHERE selected.slug=:category AND selected.active
              AND (selected.category_id=c.category_id OR selected.category_id=c.parent_id)))
            AND (:brand IS NULL OR b.slug=:brand)
            AND (:q IS NULL OR p.name ILIKE '%'||:q||'%' OR p.short_description ILIKE '%'||:q||'%' OR b.name ILIKE '%'||:q||'%')"""),filters).scalar_one())
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(page, 1), pages)
        if not q:
            products = conn.execute(text(f"""SELECT p.product_id::text,p.name,p.slug,p.description,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,p.rating_avg::float AS rating_avg,
          p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,b.name AS brand,c.name AS category
          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
          LEFT JOIN commerce.brands b USING(brand_id)
          WHERE p.active AND (:category IS NULL OR EXISTS (
            SELECT 1 FROM commerce.categories selected WHERE selected.slug=:category AND selected.active
              AND (selected.category_id=c.category_id OR selected.category_id=c.parent_id)))
            AND (:brand IS NULL OR b.slug=:brand)
            AND (:q IS NULL OR p.name ILIKE '%'||:q||'%' OR p.short_description ILIKE '%'||:q||'%' OR b.name ILIKE '%'||:q||'%')
          ORDER BY {sort_options[sort]} LIMIT :limit OFFSET :offset"""),
          {**filters,"limit":page_size,"offset":(page-1)*page_size}).mappings().all()
            effective_search_mode=None
            search_used_fallback=False
        hero_banners = conn.execute(text("""SELECT title,subtitle,image_url,link_url FROM commerce.banners
          WHERE position='home_hero' AND active AND (starts_at IS NULL OR starts_at<=now())
          AND (ends_at IS NULL OR ends_at>now()) ORDER BY sort_order,banner_id LIMIT 4""")).mappings().all() if not category and not q else []
        hero_banners = [dict(banner) for banner in hero_banners]
        hero_banner = hero_banners[0] if hero_banners else None
        selected_category_name = next((c["name"] for c in categories if c["slug"] == category), None)
    pagination_query = urlencode({key:value for key,value in {"category":category,"q":q,"brand":brand,"sort":sort,"mode":mode if q else None}.items() if value})
    if category:
        aid,sid=_visitor(request);_track(aid,sid,"view_category",_buyer_id(request),{"category":category})
    if q and q.strip():
        aid,sid=_visitor(request);_track(aid,sid,"search",_buyer_id(request),
            {"has_query":True,"query":q,"mode":effective_search_mode,"result_count":total,
             "used_fallback":search_used_fallback,
             "filters":{key:value for key,value in filters.items() if key not in {"q","category","brand"} and value},
             "category":filters.get("category"),"brand":filters.get("brand"),
             "result_product_ids":[str(item["product_id"]) for item in products],
             "result_positions":{str(item["product_id"]):index for index,item in enumerate(products,1)}})
    return _page(request,"home.html",{"products":products,"categories":categories,"brands":brands,
      "selected_category":category,"selected_category_name":selected_category_name,"selected_brand":brand,
      "search":q or "","sort":sort,"page":page,"pages":pages,"total_products":total,
      "pagination_query":pagination_query,"hero_banner":hero_banner,"hero_banners":hero_banners,
      "search_mode":effective_search_mode,"search_used_fallback":search_used_fallback})


@router.get("/shop/pages/{slug}", response_class=HTMLResponse, include_in_schema=False)
def shop_policy_page(request: Request, slug: str):
    page = POLICY_PAGES.get(slug)
    if page is None:
        raise HTTPException(404, "Không tìm thấy trang")
    anonymous_id, session_id = _visitor(request)
    _track(anonymous_id, session_id, "page_view", _buyer_id(request), {"page":f"policy:{slug}"})
    return _page(request, "policy.html", {"page":page, "policy_slug":slug})


@router.get("/shop/api/suggest")
def shop_suggest(request:Request,q:str=""):
    query=" ".join(q.split())[:80]
    if len(query)<2:
        return {"products":[],"categories":[],"keywords":[]}
    client_ip=request.client.host if request.client else "unknown"
    now=time.monotonic()
    with _suggest_lock:
        timestamps=_suggest_requests[client_ip]
        while timestamps and now-timestamps[0]>60:
            timestamps.popleft()
        if len(timestamps)>=30:
            raise HTTPException(429,"Bạn đang tìm kiếm quá nhanh. Vui lòng thử lại sau.",headers={"Retry-After":"60"})
        timestamps.append(now)
        if len(_suggest_requests)>2048:
            for key in list(_suggest_requests)[:512]:
                if not _suggest_requests[key]: _suggest_requests.pop(key,None)
    with engine.connect() as conn:
        products=conn.execute(text("""SELECT name,slug FROM commerce.products
          WHERE active AND unaccent(lower(name)) LIKE '%'||unaccent(lower(:q))||'%'
          ORDER BY sold_count DESC,product_id LIMIT 5"""),{"q":query}).mappings().all()
        categories=conn.execute(text("""SELECT name,slug FROM commerce.categories WHERE active
          AND unaccent(lower(name)) LIKE '%'||unaccent(lower(:q))||'%'
          ORDER BY sort_order,name LIMIT 4"""),{"q":query}).mappings().all()
        keywords=conn.execute(text("""SELECT properties->>'query' AS query,count(*) AS searches
          FROM analytics.events WHERE event_name='search' AND properties ? 'query'
          AND unaccent(lower(properties->>'query')) LIKE '%'||unaccent(lower(:q))||'%'
          GROUP BY properties->>'query' ORDER BY searches DESC,query LIMIT 4"""),{"q":query}).mappings().all()
    return {"products":[{"name":r["name"],"url":f"/shop/products/{quote(r['slug'])}"} for r in products],
            "categories":[{"name":r["name"],"url":f"/shop?category={quote(r['slug'])}"} for r in categories],
            "keywords":[r["query"] for r in keywords]}


@router.post("/shop/api/assistant")
async def shop_assistant(request:Request,question:str=Form(""),image:UploadFile|None=File(None),
                         conversation:str=Form("[]",max_length=6000),
                         context_product_ids:str=Form("[]",max_length=3000)):
    question=" ".join(question.split())[:400]
    image_search=image is not None and bool(image.filename)
    if not question and not image_search:
        raise HTTPException(422,"Hãy nhập câu hỏi hoặc chọn một ảnh sản phẩm.")
    if question and len(question)<2:
        raise HTTPException(422,"Câu hỏi cần ít nhất 2 ký tự.")
    try:
        raw_history=json.loads(conversation)
    except (TypeError,ValueError):
        raw_history=[]
    history=[{"role":item["role"],"content":str(item["content"])[:400]}
             for item in raw_history if isinstance(item,dict) and item.get("role") in {"user","assistant"}
             and isinstance(item.get("content"),str)][-6:] if isinstance(raw_history,list) else []
    intent=message_intent(question,image_search)
    context_products=_assistant_context_products(context_product_ids)
    for item in context_products:
        item["_retrieval_source"]="conversation_context"
    search_methods=[]
    search_query, search_filters = parse_commerce_intent(question) if question else ("", {})
    if intent=="conversation":
        products=[]
    elif image_search:
        content=await image.read(5*1024*1024+1)
        if len(content)>5*1024*1024:
            raise HTTPException(413,"Ảnh tìm kiếm tối đa 5 MB.")
        ctype=(image.content_type or "").lower()
        signatures={"image/jpeg":content.startswith(b"\xff\xd8\xff"),
          "image/png":content.startswith(b"\x89PNG\r\n\x1a\n"),
          "image/webp":content.startswith(b"RIFF") and content[8:12]==b"WEBP"}
        if ctype not in signatures or not signatures[ctype]:
            raise HTTPException(415,"Chỉ nhận ảnh JPEG, PNG hoặc WebP hợp lệ.")
        try:
            with Image.open(io.BytesIO(content)) as uploaded_image:
                if uploaded_image.format not in {"JPEG","PNG","WEBP"} or uploaded_image.width*uploaded_image.height>25_000_000:
                    raise HTTPException(413,"Ảnh không đúng định dạng hoặc có kích thước điểm ảnh quá lớn.")
                uploaded_image.verify()
        except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as exc:
            raise HTTPException(415,"Tệp tải lên không phải ảnh hợp lệ.") from exc
        try:
            vector=embed_image_bytes(content,{"image/jpeg":".jpg","image/png":".png","image/webp":".webp"}[ctype])
            image_rows=search_by_image_vector(vector,12)
            search_methods.append("image-to-image")
        except Exception as exc:
            logging.getLogger(__name__).exception("Image search embedding/retrieval failed")
            raise HTTPException(503,"Chức năng tìm bằng ảnh chưa sẵn sàng. Hãy kiểm tra model CLIP và embedding gallery.") from exc
        rankings=[(image_rows,1.2)]
        if context_products:
            rankings.append((context_products,0.65))
        for item in image_rows: item["_retrieval_source"]="image"
        if question:
            text_result=search_catalog(search_query,filters=search_filters,sort="relevance",page=1,page_size=12,mode="hybrid")
            search_methods.append("catalog-text")
            text_rows=text_result.products
            for item in text_rows: item["_retrieval_source"]="text"
            rankings.append((text_rows,1.0))
            try:
                clip_rows=search_by_text_clip(search_query,12)
                search_methods.append("text-to-image")
                for item in clip_rows: item["_retrieval_source"]="text-image"
                rankings.append((clip_rows,0.85))
            except Exception:
                logging.getLogger(__name__).info("CLIP text-to-image retrieval unavailable; keeping other search results",exc_info=True)
        products=filter_ranked_products(fuse_product_rankings(*rankings,limit=24),search_filters)[:8]
    else:
        result=search_catalog(search_query,filters=search_filters,sort="relevance",page=1,page_size=12,mode="hybrid")
        search_methods.append("catalog-text")
        text_rows=result.products
        for item in text_rows: item["_retrieval_source"]="text"
        rankings=[(text_rows,1.0)]
        if context_products:
            rankings.append((context_products,0.65))
        try:
            clip_rows=search_by_text_clip(search_query,12)
            search_methods.append("text-to-image")
            for item in clip_rows: item["_retrieval_source"]="text-image"
            rankings.append((clip_rows,0.85))
        except Exception:
            logging.getLogger(__name__).info("CLIP text-to-image retrieval unavailable; keeping catalog search results",exc_info=True)
        products=filter_ranked_products(fuse_product_rankings(*rankings,limit=24),search_filters)[:6]
    rag_products=products if products or search_filters else context_products
    answer,source=answer_from_catalog(question,rag_products,image_search=image_search,conversation=history)
    if search_filters and not products:
        answer += " Hãy thử bỏ bớt điều kiện giá, màu sắc hoặc danh mục để mở rộng kết quả."
    elif search_filters:
        answer += " Mình đã áp dụng bộ lọc: " + ", ".join(f"{key}={value}" for key,value in search_filters.items()) + "."
    event_query=question or "Tìm bằng ảnh"
    aid,sid=_visitor(request)
    search_type="multimodal" if image_search and question else "image" if image_search else "text"
    _track(aid,sid,"assistant_message",_buyer_id(request),{"intent":intent,"search_type":search_type,
      "turns_in_context":len(history)//2,"has_image":image_search,"query_length":len(question)})
    if intent!="conversation":
        _track(aid,sid,"search",_buyer_id(request),{"query":event_query,"mode":"assistant_"+search_type,
          "search_type":search_type,"result_count":len(products),"retrieval_sources":search_methods,
          "filters":search_filters,"result_product_ids":[item["product_id"] for item in products]})
    public=[{key:item.get(key) for key in ("product_id","name","slug","price","stock","short_description",
        "category","brand","image_url","matched_image","similarity","rating_avg","rating_count","retrieval_sources")}
        for item in products]
    return {"answer":answer,"products":public,"source":source,"intent":intent,"applied_filters":search_filters,
            "search_type":search_type,
            "search_methods":search_methods}


@router.get("/shop/products/{slug}",response_class=HTMLResponse,include_in_schema=False)
def product_page(request:Request,slug:str,notice:str|None=None,ref:str|None=None,q:str|None=None,
                 pos:int|None=None,mode:str|None=None):
    with engine.connect() as conn:
        product=conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.description,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,p.rating_avg::float AS rating_avg,
          p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,p.sale_ends_at,b.name AS brand,
          (SELECT coalesce(json_agg(json_build_object('url',pi.url,'alt',pi.alt,'sort_order',pi.sort_order)
            ORDER BY pi.sort_order),'[]'::json) FROM commerce.product_images pi WHERE pi.product_id=p.product_id) AS images,
          c.name AS category,c.slug AS category_slug FROM commerce.products p
          LEFT JOIN commerce.categories c USING(category_id) LEFT JOIN commerce.brands b USING(brand_id)
          WHERE p.slug=:slug AND p.active"""),{"slug":slug}).mappings().first()
    if not product: raise HTTPException(404,"Không tìm thấy sản phẩm")
    product = dict(product)
    gallery = list(product["images"] or [])
    if product["image_url"] and not any(image.get("url") == product["image_url"] for image in gallery):
        gallery.insert(0, {"url":product["image_url"],"alt":product["name"],"sort_order":0})
    product["images"] = gallery
    spec_labels = {
        "loai":"Loại sản phẩm", "nguon_ma":"Mã tham chiếu", "bao_hanh_mau":"Bảo hành mẫu",
        "khoi_luong_kg":"Khối lượng (kg)", "kich_thuoc_cm":"Kích thước (cm)",
        "color":"Màu sắc", "material":"Chất liệu", "capacity":"Dung tích",
        "weight":"Khối lượng", "dimensions":"Kích thước",
    }
    dimension_labels = {"depth":"Chiều sâu", "width":"Chiều rộng", "height":"Chiều cao", "length":"Chiều dài"}
    product["spec_rows"] = []
    for key, value in (product["specs"] or {}).items():
        if isinstance(value, dict):
            value = " · ".join(f"{dimension_labels.get(part, part.replace('_', ' ').capitalize())}: {amount}"
                               for part, amount in value.items())
        elif isinstance(value, (list, tuple)):
            value = ", ".join(str(part) for part in value)
        product["spec_rows"].append({"label":spec_labels.get(key.lower(), key.replace("_", " ").capitalize()),
                                      "value":value})
    with engine.connect() as conn:
        reviews = conn.execute(text("""SELECT rating,title,body,created_at FROM commerce.reviews
          WHERE product_id=:id AND active ORDER BY created_at DESC LIMIT 8"""),{"id":product["product_id"]}).mappings().all()
    notices={"quantity":"Số lượng phải từ 1 đến 99 chiếc.",
             "stock":"Tồn kho không đủ cho số lượng bạn chọn. Giỏ hàng chưa thay đổi."}
    aid,sid=_visitor(request)
    event={"product_id":product["product_id"],"slug":slug}
    if ref in {"search","assistant"} and q:
        event.update({"ref":ref,"query":q[:120],"position":pos,"mode":mode})
    _track(aid,sid,"view_product",_buyer_id(request),event)
    related=get_related_products(product["product_id"],product.get("category_slug"),4)
    return _page(request,"product.html",{"product":product,"reviews":reviews,"notice":notices.get(notice),
      "related_products":related,"search_ref":ref=="search"})


@router.post("/shop/cart/add/{product_id}",include_in_schema=False)
def cart_add(request:Request,product_id:str,quantity:int=Form(1)):
    owner,customer=_cart_key(request)
    with engine.begin() as conn:
        product=conn.execute(text("SELECT product_id,stock,name,slug FROM commerce.products WHERE product_id=:id AND active FOR UPDATE"),{"id":product_id}).first()
        if not product: raise HTTPException(404,"Sản phẩm không tồn tại")
        if quantity<1 or quantity>99: return RedirectResponse(f"/shop/products/{product[3]}?notice=quantity",status_code=303)
        cart=_get_cart(conn,owner,customer,False)
        row=conn.execute(text("SELECT quantity FROM commerce.cart_items WHERE cart_id=:c AND product_id=:p"),{"c":cart,"p":product_id}).first() if cart else None
        new_quantity=(row[0] if row else 0)+quantity
        if new_quantity>99: return RedirectResponse(f"/shop/products/{product[3]}?notice=quantity",status_code=303)
        if new_quantity>product[1]: return RedirectResponse(f"/shop/products/{product[3]}?notice=stock",status_code=303)
        if not cart: cart=_get_cart(conn,owner,customer)
        conn.execute(text("""INSERT INTO commerce.cart_items(cart_id,product_id,quantity) VALUES (:c,:p,:q)
          ON CONFLICT(cart_id,product_id) DO UPDATE SET quantity=commerce.cart_items.quantity+EXCLUDED.quantity"""),
          {"c":cart,"p":product_id,"q":quantity})
    aid,sid=_visitor(request);_track(aid,sid,"add_to_cart",customer,{"product_id":product_id,"quantity":quantity})
    response=RedirectResponse("/shop/cart",status_code=303);response.set_cookie("shop_visitor",aid,max_age=COOKIE_AGE,samesite="lax",secure=_secure_cookie(request))
    return response


@router.get("/shop/cart",response_class=HTMLResponse,include_in_schema=False)
def cart_page(request:Request,error:str|None=None,status_code:int=200):
    owner,_=_cart_key(request)
    with engine.connect() as conn:
        items=_cart_items(conn,owner)
    subtotal,unavailable=_cart_totals(items)
    aid,sid=_visitor(request);_track(aid,sid,"page_view",_buyer_id(request),{"page":"cart"})
    return _page(request,"cart.html",{"items":items,"subtotal":subtotal,"error":error,"unavailable":unavailable},status_code)


@router.post("/shop/cart/update",include_in_schema=False)
def cart_update(request:Request,product_id:str=Form(...),quantity:int=Form(...)):
    owner,_=_cart_key(request)
    if quantity<0: return cart_page(request,"Số lượng không hợp lệ.",422)
    if quantity>99: return cart_page(request,"Mỗi sản phẩm chỉ được đặt tối đa 99 chiếc.",422)
    validation_error=None
    with engine.begin() as conn:
        cart=_get_cart(conn,owner,_buyer_id(request),False)
        if not cart: return RedirectResponse("/shop/cart",status_code=303)
        item=conn.execute(text("""SELECT p.stock,p.active,i.quantity,p.name FROM commerce.cart_items i
          JOIN commerce.products p USING(product_id) WHERE i.cart_id=:c AND i.product_id=:p FOR UPDATE OF i,p"""),
          {"c":cart,"p":product_id}).first()
        if not item: return RedirectResponse("/shop/cart",status_code=303)
        if quantity==0:
            conn.execute(text("DELETE FROM commerce.cart_items WHERE cart_id=:c AND product_id=:p"),{"c":cart,"p":product_id})
            event="remove_from_cart"
        else:
            if not item[1]: validation_error=f"{item[3]} hiện không còn được bán. Hãy xóa sản phẩm khỏi giỏ."
            elif quantity>item[0]: validation_error=f"Tồn kho {item[3]} hiện chỉ còn {item[0]} chiếc."
            else:
                conn.execute(text("UPDATE commerce.cart_items SET quantity=:q WHERE cart_id=:c AND product_id=:p"),{"q":quantity,"c":cart,"p":product_id})
                event="add_to_cart"
    if validation_error: return cart_page(request,validation_error,409)
    aid,sid=_visitor(request);_track(aid,sid,event,_buyer_id(request),{"product_id":product_id,"quantity":quantity})
    return RedirectResponse("/shop/cart",status_code=303)


@router.get("/shop/register",response_class=HTMLResponse,include_in_schema=False)
def register_page(request:Request): return _page(request,"account.html",{"mode":"register","error":None})


def _auth_limited_response(request:Request,mode:str,retry_after:int,next_path:str|None=None):
    response=_page(request,"account.html",{"mode":mode,"error":"Bạn đã thử quá nhiều lần. Vui lòng chờ trước khi thử lại.","next":next_path},429)
    response.headers["Retry-After"]=str(retry_after)
    return response


@router.post("/shop/register",include_in_schema=False)
def register(request:Request,email:str=Form(...),password:str=Form(...),full_name:str=Form(...),phone:str=Form("")):
    email=email.strip().lower();full_name=full_name.strip()
    if len(password)<8 or "@" not in email or len(full_name)<2:
        return _page(request,"account.html",{"mode":"register","error":"Vui lòng nhập email hợp lệ, tên và mật khẩu ít nhất 8 ký tự."},400)
    customer=str(uuid4());aid,_=_visitor(request);email_key=_auth_key(email);ip_key=_auth_ip(request)
    limited=False;created=False
    with engine.begin() as conn:
        limited=_auth_rate_limited(conn,"register",email_key,ip_key)
        if not limited:
            inserted=conn.execute(text("""INSERT INTO commerce.customers(customer_id,email,password_hash,full_name,phone)
              VALUES (:id,:e,:p,:n,:phone) ON CONFLICT(email) DO NOTHING RETURNING customer_id::text"""),
              {"id":customer,"e":email,"p":_password_hash(password),"n":full_name,"phone":phone.strip() or None}).first()
            created=inserted is not None
            if created:
                _merge_cart(conn,aid,customer)
            _record_auth_attempt(conn,"register",email_key,ip_key,created)
    if limited: return _auth_limited_response(request,"register",REGISTER_WINDOW_MINUTES*60)
    if not created: return _page(request,"account.html",{"mode":"register","error":"Email đã được sử dụng."},409)
    token=jwt.encode({"sub":customer,"scope":"buyer","exp":datetime.now(timezone.utc)+timedelta(days=14)},SECRET,algorithm="HS256")
    _track(aid,_visitor(request)[1],"sign_up",customer)
    response=RedirectResponse("/shop",status_code=303);response.set_cookie("buyer_token",token,max_age=COOKIE_AGE,httponly=True,samesite="lax",secure=_secure_cookie(request))
    response.set_cookie("shop_visitor",aid,max_age=COOKIE_AGE,samesite="lax",secure=_secure_cookie(request))
    return response


@router.get("/shop/login",response_class=HTMLResponse,include_in_schema=False)
def login_page(request:Request,next:str="/shop"): return _page(request,"account.html",{"mode":"login","error":None,"next":next})


@router.post("/shop/login",include_in_schema=False)
def login(request:Request,email:str=Form(...),password:str=Form(...),next:str=Form("/shop")):
    email=email.strip().lower();email_key=_auth_key(email);ip_key=_auth_ip(request)
    limited=False;row=None;authenticated=False;staff_row=None;staff_authenticated=False
    with engine.begin() as conn:
        limited=_auth_rate_limited(conn,"login",email_key,ip_key)
        if not limited:
            row=conn.execute(text("SELECT customer_id::text,password_hash,active FROM commerce.customers WHERE email=:e"),{"e":email}).first()
            authenticated=bool(row and row[2] and _password_ok(password,row[1]))
            if not authenticated:
                staff_row=conn.execute(text("SELECT u.role,u.password_hash,u.active FROM app_users u JOIN app_roles r ON r.name=u.role WHERE u.username=:u"),{"u":email}).first()
                staff_authenticated=bool(staff_row and staff_row[2] and _password_ok(password,staff_row[1]))
            _record_auth_attempt(conn,"login",email_key,ip_key,authenticated or staff_authenticated)
    if limited: return _auth_limited_response(request,"login",LOGIN_WINDOW_MINUTES*60,next)
    target=next if next.startswith("/shop") else "/shop"
    if staff_authenticated:
        exp=datetime.now(timezone.utc)+timedelta(hours=8)
        token=jwt.encode({"sub":email,"role":staff_row[0],"scope":"staff","exp":exp},SECRET,algorithm="HS256")
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO audit_logs(actor,action,target,result,ip) VALUES (:a,'login','storefront','success',:ip)"),
                         {"a":email,"ip":request.client.host if request.client else None})
        response=RedirectResponse(target,status_code=303)
        response.set_cookie("analytics_staff_session",token,max_age=60*60*8,httponly=True,
                            samesite="lax",secure=_secure_cookie(request),path="/")
        response.delete_cookie("buyer_token",path="/")
        return response
    if not authenticated:
        return _page(request,"account.html",{"mode":"login","error":"Email hoặc mật khẩu không đúng.","next":next},401)
    aid,sid=_visitor(request)
    with engine.begin() as conn: _merge_cart(conn,aid,row[0])
    _track(aid,sid,"login",row[0])
    token=jwt.encode({"sub":row[0],"scope":"buyer","exp":datetime.now(timezone.utc)+timedelta(days=14)},SECRET,algorithm="HS256")
    response=RedirectResponse(target,status_code=303);response.set_cookie("buyer_token",token,max_age=COOKIE_AGE,httponly=True,samesite="lax",secure=_secure_cookie(request))
    response.set_cookie("shop_visitor",aid,max_age=COOKIE_AGE,samesite="lax",secure=_secure_cookie(request))
    return response


@router.post("/shop/logout",include_in_schema=False)
def shop_logout():
    response=RedirectResponse("/shop",status_code=303);response.delete_cookie("buyer_token");return response


@router.get("/shop/checkout",response_class=HTMLResponse,include_in_schema=False)
def checkout_page(request:Request):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
    owner,_=_cart_key(request)
    context=_checkout_context(owner,customer)
    if not context["profile"]: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
    if not context["items"]: return RedirectResponse("/shop/cart",status_code=303)
    if context["blocked"]: context["error"]="Có sản phẩm đã hết hàng hoặc không đủ số lượng. Vui lòng cập nhật giỏ hàng trước khi đặt."
    aid,sid=_visitor(request);_track(aid,sid,"begin_checkout",customer)
    return _page(request,"checkout.html",context,409 if context["blocked"] else 200)


@router.post("/shop/checkout/coupon-preview",include_in_schema=False)
def checkout_coupon_preview(request:Request,code:str=Form("")):
    customer=_buyer_id(request)
    if not customer: raise HTTPException(401,"Vui lòng đăng nhập để áp dụng mã ưu đãi.")
    owner,_=_cart_key(request)
    with engine.connect() as conn:
        items=_cart_items(conn,owner)
        subtotal,_=_cart_totals(items)
        try:
            coupon,discount=_coupon_quote(conn,code,subtotal)
        except HTTPException as exc:
            return JSONResponse({"ok":False,"message":exc.detail},status_code=422)
    return {"ok":True,"code":coupon["code"] if coupon else "","discount":float(discount),
            "total":float(subtotal-discount)}


@router.post("/shop/checkout",include_in_schema=False)
def checkout(request:Request,shipping_name:str=Form(...),shipping_phone:str=Form(...),shipping_address:str=Form(...),
             note:str=Form(""),payment_method:str=Form("cod"),coupon_code:str=Form("")):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
    shipping_name=shipping_name.strip();shipping_phone=shipping_phone.strip()
    shipping_address=shipping_address.strip();note=note.strip()
    payment_method=payment_method.strip().lower()
    coupon_code=coupon_code.strip().upper()[:64]
    form_values={"shipping_name":shipping_name,"shipping_phone":shipping_phone,
                 "shipping_address":shipping_address,"note":note,"coupon_code":coupon_code}
    if payment_method not in {"cod","vnpay","momo"} or (payment_method=="vnpay" and not _vnpay_configured()) \
       or (payment_method=="momo" and not _momo_configured()):
        owner,_=_cart_key(request);context=_checkout_context(owner,customer,**form_values)
        context["error"]="Phương thức thanh toán chưa được cấu hình. Vui lòng chọn COD hoặc thử lại sau."
        return _page(request,"checkout.html",context,422)
    phone_digits=re.sub(r"\D", "", shipping_phone)
    valid_phone=bool(re.fullmatch(r"[0-9+().\-\s]+",shipping_phone)) and 8<=len(phone_digits)<=15
    if not 2<=len(shipping_name)<=100 or not valid_phone or not 8<=len(shipping_address)<=300 or len(note)>500:
        owner,_=_cart_key(request);context=_checkout_context(owner,customer,**form_values)
        if not context["profile"]: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
        if not context["items"]: return RedirectResponse("/shop/cart",status_code=303)
        context["error"]="Vui lòng kiểm tra họ tên (2–100 ký tự), số điện thoại (8–15 chữ số), địa chỉ (8–300 ký tự) và ghi chú (tối đa 500 ký tự)."
        return _page(request,"checkout.html",context,422)
    owner,_=_cart_key(request);order_id=str(uuid4());payment_id=str(uuid4())
    aid,sid=_visitor(request)
    try:
        with engine.begin() as conn:
            if not conn.execute(text("SELECT 1 FROM commerce.customers WHERE customer_id=:id AND active"),{"id":customer}).first():
                return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
            items=conn.execute(text("""SELECT p.product_id,p.name,p.price,p.stock,i.quantity,p.active FROM commerce.carts c
             JOIN commerce.cart_items i USING(cart_id) JOIN commerce.products p USING(product_id)
             WHERE c.owner_key=:owner ORDER BY p.product_id FOR UPDATE OF p"""),{"owner":owner}).all()
            if not items: raise HTTPException(409,"Giỏ hàng đang trống")
            for item in items:
                if not item[5]: raise HTTPException(409,f"{item[1]} hiện không còn được bán. Vui lòng xóa khỏi giỏ.")
                if item[4]>item[3]: raise HTTPException(409,f"Tồn kho {item[1]} hiện chỉ còn {item[3]} chiếc. Vui lòng cập nhật giỏ.")
                if item[4]>99: raise HTTPException(409,f"Số lượng {item[1]} vượt giới hạn 99 chiếc.")
            subtotal=sum((Decimal(item[2])*item[4] for item in items),Decimal("0")).quantize(Decimal("0.01"))
            coupon,discount=_coupon_quote(conn,coupon_code,subtotal,lock=True)
            shipping=Decimal("0.00");total=max(Decimal("0.00"),subtotal-discount+shipping)
            if payment_method=="momo" and (total < Decimal("1000") or total > Decimal("10000000") or total != total.to_integral_value()):
                raise HTTPException(422,"MoMo sandbox hỗ trợ đơn từ 1.000 đến 10.000.000 ₫, tính theo đồng nguyên.")
            if coupon:
                conn.execute(text("UPDATE commerce.coupons SET used_count=used_count+1,updated_at=now() WHERE coupon_id=:id"),
                             {"id":coupon["coupon_id"]})
            txn_ref=secrets.token_hex(16) if payment_method=="vnpay" else (str(uuid4()) if payment_method=="momo" else None)
            conn.execute(text("""INSERT INTO commerce.orders(order_id,customer_id,status,payment_method,payment_status,subtotal,shipping_fee,total,
              shipping_name,shipping_phone,shipping_address,note,coupon_id,coupon_code,discount_amount,analytics_anon_id,analytics_session_id)
              VALUES (:id,:c,'pending',:method,'pending',:sub,:ship,:total,:name,:phone,:addr,:note,:coupon_id,:coupon_code,:discount,:anon,:session)"""),
              {"id":order_id,"c":customer,"method":payment_method,"sub":subtotal,"ship":shipping,"total":total,
               "name":shipping_name,"phone":shipping_phone,"addr":shipping_address,"note":note,
               "coupon_id":coupon["coupon_id"] if coupon else None,"coupon_code":coupon["code"] if coupon else None,
               "discount":discount,"anon":aid,"session":sid})
            conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
              VALUES (:id,NULL,'pending','system','checkout','Đơn hàng được tạo')"""), {"id":order_id})
            for item in items:
                conn.execute(text("""INSERT INTO commerce.order_items(order_id,product_id,product_name,unit_price,quantity,line_total)
                  VALUES (:o,:p,:n,:price,:q,:line)"""),{"o":order_id,"p":item[0],"n":item[1],"price":item[2],"q":item[4],"line":Decimal(item[2])*item[4]})
                conn.execute(text("UPDATE commerce.products SET stock=stock-:q,updated_at=now() WHERE product_id=:p"),{"q":item[4],"p":item[0]})
            conn.execute(text("INSERT INTO commerce.payments(payment_id,order_id,provider,provider_reference,amount,status) VALUES (:p,:o,:provider,:ref,:a,'pending')"),
              {"p":payment_id,"o":order_id,"provider":payment_method,"ref":txn_ref,"a":total})
            conn.execute(text("DELETE FROM commerce.cart_items WHERE cart_id IN (SELECT cart_id FROM commerce.carts WHERE owner_key=:owner)"),{"owner":owner})
            conn.execute(text("UPDATE commerce.carts SET updated_at=now() WHERE owner_key=:owner"),{"owner":owner})
        if payment_method=="cod":
            _track(aid,sid,"purchase",customer,{"order_id":order_id,"value":float(total),"currency":"VND"})
    except HTTPException as exc:
        if exc.detail=="Giỏ hàng đang trống": return RedirectResponse("/shop/cart",status_code=303)
        context=_checkout_context(owner,customer,**form_values);context["error"]=exc.detail
        if not context["profile"]: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
        if not context["items"]: return RedirectResponse("/shop/cart",status_code=303)
        return _page(request,"checkout.html",context,exc.status_code)
    if payment_method=="vnpay":
        return RedirectResponse(_vnpay_payment_url(order_id,txn_ref,total,request),status_code=303)
    if payment_method=="momo":
        try:
            pay_url=_momo_payment_url(order_id,txn_ref,total)
        except HTTPException as exc:
            _restore_failed_momo_order(order_id,owner)
            context=_checkout_context(owner,customer,**form_values)
            context["error"]=exc.detail
            return _page(request,"checkout.html",context,exc.status_code)
        return RedirectResponse(pay_url,status_code=303)
    return RedirectResponse(f"/shop/orders/{order_id}",status_code=303)


@router.get("/payments/vnpay/ipn",include_in_schema=False)
def vnpay_ipn(request:Request):
    params=dict(request.query_params)
    ok,code=_settle_vnpay(params)
    return {"RspCode":code,"Message":{"00":"Confirm Success","01":"Order not found","02":"Order already confirmed",
      "04":"Invalid amount","97":"Invalid signature","99":"Unknown error"}.get(code,"Unknown error")}


@router.get("/shop/payment/vnpay/return",include_in_schema=False)
def vnpay_return(request:Request):
    params=dict(request.query_params)
    _settle_vnpay(params)
    ref=params.get("vnp_TxnRef","")
    with engine.connect() as conn:
        row=conn.execute(text("SELECT order_id::text FROM commerce.payments WHERE provider='vnpay' AND provider_reference=:ref"),
                         {"ref":ref}).first()
    if not row: return RedirectResponse("/shop/orders?payment=not-found",status_code=303)
    return RedirectResponse(f"/shop/orders/{row[0]}?payment=returned",status_code=303)


@router.post("/payments/momo/ipn",include_in_schema=False)
async def momo_ipn(request:Request):
    try:
        params=await request.json()
    except Exception:
        return Response(status_code=400)
    if not isinstance(params,dict):
        return Response(status_code=400)
    ok,code=_settle_momo(params)
    if not ok and code=="99":
        return Response(status_code=500)
    if not ok:
        return Response(status_code=400)
    # MoMo's notification contract expects an empty successful acknowledgment.
    return Response(status_code=204)


@router.get("/shop/payment/momo/return",include_in_schema=False)
def momo_return(request:Request):
    params=dict(request.query_params)
    _settle_momo(params)
    request_id=params.get("requestId","")
    with engine.connect() as conn:
        row=conn.execute(text("SELECT order_id::text FROM commerce.payments WHERE provider='momo' AND provider_reference=:ref"),
                         {"ref":request_id}).first()
    if not row:
        return RedirectResponse("/shop/orders?payment=not-found",status_code=303)
    return RedirectResponse(f"/shop/orders/{row[0]}?payment=returned",status_code=303)


@router.get("/shop/orders",response_class=HTMLResponse,include_in_schema=False)
def my_orders(request:Request):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/orders",status_code=303)
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT order_id::text,status,payment_status,total,created_at AT TIME ZONE 'Asia/Ho_Chi_Minh' AS created_at
          FROM commerce.orders WHERE customer_id=:c ORDER BY created_at DESC"""),{"c":customer}).mappings().all()
    orders=[{**dict(row),"status_label":ORDER_LABELS.get(row["status"],row["status"]),
             "payment_label":PAYMENT_LABELS.get(row["payment_status"],row["payment_status"])} for row in rows]
    return _page(request,"orders.html",{"orders":orders,"detail":None})


@router.get("/shop/orders/{order_id}",response_class=HTMLResponse,include_in_schema=False)
def order_detail(request:Request,order_id:str):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/orders",status_code=303)
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT order_id::text,status,payment_status,payment_method,subtotal,shipping_fee,total,
          coupon_code,discount_amount,
          created_at AT TIME ZONE 'Asia/Ho_Chi_Minh' AS created_at,shipping_name,shipping_phone,shipping_address,note
          FROM commerce.orders WHERE order_id=:id AND customer_id=:c"""),{"id":order_id,"c":customer}).mappings().first()
        order=dict(row) if row else None
        if not order: raise HTTPException(404,"Không tìm thấy đơn hàng")
        items=conn.execute(text("SELECT product_name,unit_price::float AS unit_price,quantity,line_total::float AS line_total FROM commerce.order_items WHERE order_id=:id"),{"id":order_id}).mappings().all()
        history=conn.execute(text("""SELECT from_status,to_status,actor_type,note,
          created_at AT TIME ZONE 'Asia/Ho_Chi_Minh' AS created_at
          FROM commerce.order_status_history WHERE order_id=:id ORDER BY created_at,history_id"""),{"id":order_id}).mappings().all()
    history=[{**dict(event),"to_status_label":ORDER_LABELS.get(event["to_status"],event["to_status"]),
              "actor_label":{"system":"Hệ thống","buyer":"Người mua","staff":"Nhân viên"}.get(event["actor_type"],"Hệ thống")} for event in history]
    order["status_label"]=ORDER_LABELS.get(order["status"],order["status"])
    order["payment_label"]=PAYMENT_LABELS.get(order["payment_status"],order["payment_status"])
    notice="Đơn hàng đã được hủy." if request.query_params.get("cancelled")=="1" else None
    if request.query_params.get("payment")=="returned" and order["payment_method"]=="vnpay":
        notice="Đã nhận phản hồi từ VNPay. Trạng thái thanh toán sẽ cập nhật sau khi máy chủ xác minh giao dịch."
    if request.query_params.get("payment")=="returned" and order["payment_method"]=="momo":
        notice="Đã nhận phản hồi từ MoMo. Trạng thái đơn hàng đã được xác minh bằng chữ ký giao dịch."
    return _page(request,"orders.html",{"orders":[],"detail":{"order":order,"items":items,"history":history},"notice":notice})


@router.post("/shop/orders/{order_id}/cancel",include_in_schema=False)
def cancel_my_order(request:Request,order_id:str):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/orders",status_code=303)
    try:
        with engine.begin() as conn:
            order=conn.execute(text("""SELECT status,payment_status FROM commerce.orders
              WHERE order_id=:id AND customer_id=:customer FOR UPDATE"""),{"id":order_id,"customer":customer}).first()
            if not order: raise HTTPException(404,"Không tìm thấy đơn hàng")
            if order[0]!="pending": raise HTTPException(409,"Chỉ đơn đang chờ xác nhận mới có thể tự hủy.")
            if order[1]!="pending": raise HTTPException(409,"Đơn đã có thanh toán cần được nhân viên hỗ trợ xử lý.")
            conn.execute(text("""UPDATE commerce.products p SET stock=p.stock+i.quantity,updated_at=now()
              FROM commerce.order_items i WHERE i.order_id=:id AND i.product_id=p.product_id"""),{"id":order_id})
            conn.execute(text("UPDATE commerce.orders SET status='cancelled',updated_at=now() WHERE order_id=:id"),{"id":order_id})
            _release_coupon(conn,order_id)
            conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
              VALUES (:id,'pending','cancelled','buyer',:customer,'Người mua đã tự hủy đơn')"""),{"id":order_id,"customer":customer})
    except HTTPException as exc:
        if exc.status_code==409:
            return RedirectResponse(f"/shop/orders/{order_id}?error=cancel",status_code=303)
        raise
    return RedirectResponse(f"/shop/orders/{order_id}?cancelled=1",status_code=303)


def _staff(request:Request,permission:str)->str:
    header=request.headers.get("authorization","")
    token = header[7:] if header.lower().startswith("bearer ") else request.cookies.get("analytics_staff_session", "")
    if not token: raise HTTPException(401,"Cần đăng nhập quản trị")
    try:
        payload=jwt.decode(token,SECRET,algorithms=["HS256"])
        if request.cookies.get("analytics_staff_session") == token and payload.get("scope") != "staff":
            raise HTTPException(401,"Phiên nhân viên không hợp lệ")
        username=payload["sub"]
    except (jwt.PyJWTError,KeyError): raise HTTPException(401,"Token không hợp lệ")
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT u.active,r.permissions FROM app_users u JOIN app_roles r ON r.name=u.role WHERE u.username=:u"""),{"u":username}).first()
    if not row or not row[0]: raise HTTPException(401,"Tài khoản quản trị không hoạt động")
    if permission not in row[1]: raise HTTPException(403,f"Thiếu quyền {permission}")
    return username


def _assistant_context_products(raw_ids: str) -> list[dict]:
    try:
        parsed = json.loads(raw_ids)
        if not isinstance(parsed, list):
            return []
        ids = list(dict.fromkeys(UUID(item) for item in parsed if isinstance(item, str)))[:8]
    except (TypeError, ValueError, AttributeError, json.JSONDecodeError):
        return []
    if not ids:
        return []
    with engine.connect() as conn:
        rows = conn.execute(text("""SELECT p.product_id::text AS product_id,p.name,p.slug,p.description,
          p.short_description,p.price::float AS price,p.stock,p.specs,p.tags,p.rating_avg::float AS rating_avg,
          p.rating_count,b.name AS brand,b.slug AS brand_slug,c.name AS category,c.slug AS category_slug,
          (SELECT parent.slug FROM commerce.categories parent WHERE parent.category_id=c.parent_id) AS category_parent_slug,
          coalesce((SELECT pi.url FROM commerce.product_images pi WHERE pi.product_id=p.product_id
            ORDER BY pi.sort_order,pi.image_id LIMIT 1),p.image_url) AS image_url
          FROM commerce.products p LEFT JOIN commerce.brands b USING(brand_id)
          LEFT JOIN commerce.categories c USING(category_id)
          WHERE p.active AND p.product_id=ANY(CAST(:ids AS uuid[]))
          ORDER BY array_position(CAST(:ids AS uuid[]),p.product_id)"""), {"ids": ids}).mappings().all()
    return [dict(row) for row in rows]


def _slug(name:str)->str:
    import unicodedata
    normalized=unicodedata.normalize("NFKD",name.replace("đ","d").replace("Đ","D")).encode("ascii","ignore").decode()
    slug=re.sub(r"[^a-z0-9]+","-",normalized.lower()).strip("-")
    return slug or secrets.token_hex(4)


@router.get("/commerce/admin/products")
def admin_products(request:Request):
    _staff(request,"catalog:view")
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.category_id,p.description,p.price::float AS price,
          p.brand_id,p.original_price::float AS original_price,p.short_description,p.specs,p.tags,p.sold_count,
          p.rating_avg::float AS rating_avg,p.rating_count,p.is_featured,p.sale_ends_at,p.stock,p.image_url,p.active,
          b.name AS brand,(SELECT coalesce(json_agg(json_build_object('url',pi.url,'alt',pi.alt,'sort_order',pi.sort_order)
            ORDER BY pi.sort_order),'[]'::json) FROM commerce.product_images pi WHERE pi.product_id=p.product_id) AS images
          FROM commerce.products p LEFT JOIN commerce.brands b USING(brand_id) ORDER BY p.created_at DESC""")).mappings().all()
    return [dict(row) for row in rows]


def _cloudinary_config() -> tuple[str, str, str] | None:
    values=(os.getenv("CLOUDINARY_CLOUD_NAME","").strip(),os.getenv("CLOUDINARY_API_KEY","").strip(),
            os.getenv("CLOUDINARY_API_SECRET","").strip())
    if not all(values) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",values[0]): return None
    return values


def _cloudinary_signature(params:dict[str,str], api_secret:str) -> str:
    canonical="&".join(f"{key}={params[key]}" for key in sorted(params) if params[key] != "")
    return hashlib.sha1(f"{canonical}{api_secret}".encode("utf-8")).hexdigest()


async def _cloudinary_upload(cloud:str, api_key:str, api_secret:str, folder:str,
                             public_id:str, content:bytes, content_type:str) -> dict:
    timestamp=str(int(time.time()))
    signed={"folder":folder,"public_id":public_id,"timestamp":timestamp}
    data={**signed,"api_key":api_key,"signature":_cloudinary_signature(signed,api_secret)}
    async with httpx.AsyncClient(timeout=45) as client:
        response=await client.post(f"https://api.cloudinary.com/v1_1/{cloud}/image/upload",data=data,
                                   files={"file":(public_id,content,content_type)})
    if response.is_error:
        raise HTTPException(502,"Cloudinary từ chối ảnh tải lên. Hãy kiểm tra định dạng, dung lượng và cấu hình cloud.")
    result=response.json()
    if not result.get("secure_url") or not result.get("public_id"):
        raise HTTPException(502,"Cloudinary trả về kết quả ảnh không hợp lệ.")
    return result


async def _cloudinary_upload_url(cloud:str,api_key:str,api_secret:str,folder:str,
                                 public_id:str,source_url:str) -> dict:
    timestamp=str(int(time.time()))
    signed={"folder":folder,"public_id":public_id,"timestamp":timestamp}
    data={**signed,"api_key":api_key,"signature":_cloudinary_signature(signed,api_secret),"file":source_url}
    async with httpx.AsyncClient(timeout=75,follow_redirects=False) as client:
        response=await client.post(f"https://api.cloudinary.com/v1_1/{cloud}/image/upload",data=data)
    if response.is_error:
        raise HTTPException(502,"Cloudinary không thể lấy một trong các URL ảnh nguồn.")
    result=response.json()
    if not result.get("secure_url") or not result.get("public_id"):
        raise HTTPException(502,"Cloudinary trả về kết quả ảnh không hợp lệ.")
    return result


async def _cloudinary_destroy(cloud:str,api_key:str,api_secret:str,public_id:str) -> None:
    timestamp=str(int(time.time()));signed={"public_id":public_id,"timestamp":timestamp}
    data={**signed,"api_key":api_key,"signature":_cloudinary_signature(signed,api_secret)}
    async with httpx.AsyncClient(timeout=20) as client:
        response=await client.post(f"https://api.cloudinary.com/v1_1/{cloud}/image/destroy",data=data)
    if response.is_error: raise RuntimeError("Cloudinary asset cleanup failed")
    if response.json().get("result")!="ok": raise RuntimeError("Cloudinary did not remove its temporary probe image")


def _probe_png() -> bytes:
    def chunk(kind:bytes,data:bytes)->bytes:
        return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
    width=height=32
    pixels=b"".join(b"\x00"+bytes((66,132,104,255))*width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",width,height,8,6,0,0,0))+
            chunk(b"IDAT",zlib.compress(pixels))+chunk(b"IEND",b""))


@router.post("/commerce/admin/media/test-connection")
async def admin_test_cloudinary(request:Request):
    actor=_staff(request,"catalog:manage")
    config=_cloudinary_config()
    if not config: raise HTTPException(503,"Chưa cấu hình đủ biến CLOUDINARY_* trong .env.")
    cloud,api_key,api_secret=config
    public_id=f"connection-test-{secrets.token_hex(8)}"
    try:
        await _cloudinary_upload(cloud,api_key,api_secret,"moc-market/system-tests",public_id,_probe_png(),"image/png")
    except HTTPException:
        raise
    try:
        await _cloudinary_destroy(cloud,api_key,api_secret,f"moc-market/system-tests/{public_id}")
    except Exception as exc:
        logging.getLogger(__name__).exception("Cloudinary connection test succeeded but temporary asset cleanup failed")
        raise HTTPException(502,"Cloudinary nhận ảnh thử thành công nhưng không xóa được ảnh tạm. Kiểm tra thư mục moc-market/system-tests.") from exc
    _audit(actor,"cloudinary_connection_test","temporary image uploaded and removed")
    return {"ok":True,"message":"Cloudinary kết nối và upload/delete ảnh thử thành công; không thay đổi catalog."}


@router.get("/commerce/admin/media/status")
def admin_media_status(request:Request):
    _staff(request,"catalog:view")
    configured=_cloudinary_config() is not None
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT count(*) AS products,count(*) FILTER (WHERE image_count >= 4) AS ready,
          count(*) FILTER (WHERE active AND image_count < 4) AS active_missing FROM (
          SELECT p.product_id,p.active,(SELECT count(DISTINCT media.url) FROM (
            SELECT pi.url FROM commerce.product_images pi WHERE pi.product_id=p.product_id
            UNION ALL SELECT p.image_url WHERE p.image_url IS NOT NULL) media) AS image_count
          FROM commerce.products p) x""")).mappings().one()
    return {"cloudinary_configured":configured,"products":row["products"],
            "products_with_four_images":row["ready"],"active_products_below_four":row["active_missing"]}


@router.post("/commerce/admin/products/{product_id}/images/upload",status_code=201)
async def admin_upload_product_images(product_id:str,request:Request,background_tasks:BackgroundTasks,
                                      files:list[UploadFile]=File(...)):
    actor=_staff(request,"catalog:manage")
    config=_cloudinary_config()
    if not config:
        raise HTTPException(503,"Chưa cấu hình Cloudinary. Hãy điền CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY và CLOUDINARY_API_SECRET trong file .env rồi khởi động lại API.")
    if not files or len(files)>12: raise HTTPException(422,"Mỗi lần tải lên từ 1 đến 12 ảnh.")
    accepted={"image/jpeg","image/png","image/webp","image/avif"}
    pending=[]
    for file in files:
        content=await file.read(8*1024*1024+1)
        if len(content)>8*1024*1024: raise HTTPException(413,f"Ảnh {file.filename or ''} vượt quá 8 MB.")
        ctype=(file.content_type or "").lower()
        valid=(ctype=="image/jpeg" and content.startswith(b"\xff\xd8\xff")) or \
              (ctype=="image/png" and content.startswith(b"\x89PNG\r\n\x1a\n")) or \
              (ctype=="image/webp" and content.startswith(b"RIFF") and content[8:12]==b"WEBP") or \
              (ctype=="image/avif" and len(content)>=12 and content[4:8]==b"ftyp")
        if ctype not in accepted or not valid: raise HTTPException(415,"Chỉ nhận ảnh JPEG, PNG, WebP hoặc AVIF hợp lệ.")
        pending.append((content,ctype))
    with engine.connect() as conn:
        product=conn.execute(text("SELECT slug,name FROM commerce.products WHERE product_id=:id"),{"id":product_id}).first()
        if not product: raise HTTPException(404,"Không tìm thấy sản phẩm.")
        current=conn.execute(text("SELECT count(*) FROM commerce.product_images WHERE product_id=:id AND url NOT LIKE '/static/products/%'"),{"id":product_id}).scalar_one()
        if current+len(pending)>12: raise HTTPException(422,"Gallery hỗ trợ tối đa 12 ảnh cho mỗi sản phẩm.")
        start_order=current
    cloud,api_key,api_secret=config
    folder=f"moc-market/products/{_slug(product.slug)}"
    uploaded=[]
    try:
        for content,ctype in pending:
            public_id=f"image-{secrets.token_hex(8)}"
            result=await _cloudinary_upload(cloud,api_key,api_secret,folder,public_id,content,ctype)
            uploaded.append({"url":result["secure_url"],"storage_key":result["public_id"]})
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM commerce.product_images WHERE product_id=:id AND url LIKE '/static/products/%'"),{"id":product_id})
            for offset,image in enumerate(uploaded):
                order=start_order+offset
                conn.execute(text("""INSERT INTO commerce.product_images(product_id,url,alt,sort_order,storage_provider,storage_key)
                  VALUES (:id,:url,:alt,:sort,'cloudinary',:key) ON CONFLICT(product_id,url) DO UPDATE SET
                  alt=EXCLUDED.alt,sort_order=EXCLUDED.sort_order,storage_provider=EXCLUDED.storage_provider,storage_key=EXCLUDED.storage_key"""),
                  {"id":product_id,"url":image["url"],"alt":product.name,"sort":order,"key":image["storage_key"]})
            if start_order==0 and uploaded:
                conn.execute(text("UPDATE commerce.products SET image_url=:url,updated_at=now() WHERE product_id=:id"),
                             {"id":product_id,"url":uploaded[0]["url"]})
    except HTTPException:
        for image in uploaded:
            try: await _cloudinary_destroy(cloud,api_key,api_secret,image["storage_key"])
            except Exception: logging.getLogger(__name__).exception("Cloudinary rollback cleanup failed")
        raise
    except Exception as exc:
        logging.getLogger(__name__).exception("Unable to persist Cloudinary product gallery")
        for image in uploaded:
            try: await _cloudinary_destroy(cloud,api_key,api_secret,image["storage_key"])
            except Exception: logging.getLogger(__name__).exception("Cloudinary rollback cleanup failed")
        raise HTTPException(502,"Không thể lưu gallery ảnh vào cơ sở dữ liệu.") from exc
    _audit(actor,"product_images_upload",f"{product_id}:{len(uploaded)}")
    if background_tasks:
        background_tasks.add_task(embed_product_images,product_id=product_id)
    return {"uploaded":uploaded,"count":len(uploaded),"total_images":start_order+len(uploaded)}


@router.post("/commerce/admin/products/{product_id}/images/import-urls",status_code=201)
async def admin_import_product_image_urls(product_id:str,body:ProductImageUrlImport,request:Request,
                                          background_tasks:BackgroundTasks):
    actor=_staff(request,"catalog:manage")
    config=_cloudinary_config()
    if not config: raise HTTPException(503,"Chưa cấu hình Cloudinary trong .env.")
    with engine.connect() as conn:
        product=conn.execute(text("SELECT slug,name FROM commerce.products WHERE product_id=:id"),{"id":product_id}).first()
        if not product: raise HTTPException(404,"Không tìm thấy sản phẩm.")
        existing=conn.execute(text("SELECT source_url FROM commerce.product_images WHERE product_id=:id AND source_url IS NOT NULL"),
                              {"id":product_id}).scalars().all()
        wanted=[url for url in body.source_urls if url not in existing]
        count=conn.execute(text("SELECT count(*) FROM commerce.product_images WHERE product_id=:id AND url NOT LIKE '/static/products/%'"),
                           {"id":product_id}).scalar_one()
        if count+len(wanted)>12: raise HTTPException(422,"Gallery hỗ trợ tối đa 12 ảnh cho mỗi sản phẩm.")
    if not wanted: return {"uploaded":[],"count":0,"total_images":count,"skipped_existing":len(body.source_urls)}
    cloud,api_key,api_secret=config
    folder=f"moc-market/products/{_slug(product.slug)}"
    uploaded=[];failed=[]
    for source_url in wanted:
        public_id=f"source-{hashlib.sha256(source_url.encode()).hexdigest()[:20]}"
        try:
            result=await _cloudinary_upload_url(cloud,api_key,api_secret,folder,public_id,source_url)
            uploaded.append({"url":result["secure_url"],"storage_key":result["public_id"],"source_url":source_url})
        except HTTPException as exc:
            failed.append({"source_url":source_url,"error":exc.detail})
    if not uploaded:
        return {"uploaded":[],"count":0,"total_images":count,"skipped_existing":len(body.source_urls)-len(wanted),"failed":failed}
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM commerce.product_images WHERE product_id=:id AND url LIKE '/static/products/%'"),{"id":product_id})
            for offset,image in enumerate(uploaded):
                conn.execute(text("""INSERT INTO commerce.product_images(product_id,url,alt,sort_order,storage_provider,storage_key,source_url)
                  VALUES (:id,:url,:alt,:sort,'cloudinary',:key,:source)
                  ON CONFLICT(product_id,source_url) WHERE source_url IS NOT NULL DO UPDATE SET
                  url=EXCLUDED.url,alt=EXCLUDED.alt,sort_order=EXCLUDED.sort_order,
                  storage_provider=EXCLUDED.storage_provider,storage_key=EXCLUDED.storage_key"""),
                  {"id":product_id,"url":image["url"],"alt":product.name,"sort":count+offset,
                   "key":image["storage_key"],"source":image["source_url"]})
            if count==0 and uploaded:
                conn.execute(text("UPDATE commerce.products SET image_url=:url,updated_at=now() WHERE product_id=:id"),
                             {"id":product_id,"url":uploaded[0]["url"]})
    except Exception as exc:
        logging.getLogger(__name__).exception("Bulk source image import failed")
        for image in uploaded:
            try: await _cloudinary_destroy(cloud,api_key,api_secret,image["storage_key"])
            except Exception: logging.getLogger(__name__).exception("Cloudinary rollback cleanup failed")
        if isinstance(exc,HTTPException): raise
        raise HTTPException(502,"Không thể nhập gallery ảnh từ URL nguồn.") from exc
    _audit(actor,"product_images_import_urls",f"{product_id}:{len(uploaded)}")
    if background_tasks:
        background_tasks.add_task(embed_product_images,product_id=product_id)
    return {"uploaded":uploaded,"count":len(uploaded),"total_images":count+len(uploaded),
            "skipped_existing":len(body.source_urls)-len(wanted),"failed":failed}


@router.get("/commerce/admin/embeddings")
def admin_embedding_status(request:Request):
    _staff(request,"catalog:view")
    return embedding_status()


@router.get("/commerce/admin/image-embeddings")
def admin_image_embedding_status(request:Request):
    _staff(request,"catalog:view")
    return image_embedding_status()


def _background_embed_product_images(product_id: str | None = None, force: bool = False) -> None:
    try:
        embed_product_images(product_id=product_id,force=force)
    except Exception:
        logging.getLogger(__name__).exception("Background product image embedding failed")


@router.post("/commerce/admin/image-embeddings/rebuild",status_code=202)
def admin_rebuild_image_embeddings(request:Request,background_tasks:BackgroundTasks,force:bool=False):
    actor=_staff(request,"catalog:manage")
    status=image_embedding_status()
    background_tasks.add_task(_background_embed_product_images,force=force)
    _audit(actor,"image_embedding_rebuild_requested",f"pending={status['pending_images']}")
    return {"accepted":True,"pending_images":status["pending_images"],"force":force}


def _background_embed_product(product_id: str) -> None:
    embed_product_id(product_id)


def _background_rebuild_embeddings() -> None:
    try:
        rebuild_product_embeddings()
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Background catalog embedding rebuild failed")


@router.post("/commerce/admin/embeddings/rebuild", status_code=202)
def admin_rebuild_embeddings(request:Request,background_tasks:BackgroundTasks):
    actor=_staff(request,"catalog:manage")
    status=embedding_status()
    _audit(actor,"embedding_rebuild_requested",f"pending={status['pending_products']}")
    background_tasks.add_task(_background_rebuild_embeddings)
    return {"accepted":True,"pending_products":status["pending_products"]}


@router.get("/commerce/categories")
def commerce_categories():
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT child.category_id,child.name,child.slug,child.parent_id,child.icon,child.sort_order,
          parent.name AS parent_name,parent.slug AS parent_slug FROM commerce.categories child
          LEFT JOIN commerce.categories parent ON parent.category_id=child.parent_id
          WHERE child.active ORDER BY coalesce(parent.sort_order,child.sort_order),parent.name,child.sort_order,child.name""")).mappings().all()
    return [dict(row) for row in rows]


@router.get("/commerce/brands")
def commerce_brands():
    with engine.connect() as conn:
        rows=conn.execute(text("SELECT brand_id,name,slug,logo_url FROM commerce.brands WHERE active ORDER BY name")).mappings().all()
    return [dict(row) for row in rows]


@router.get("/commerce/admin/categories")
def admin_categories(request:Request):
    _staff(request,"catalog:view")
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT c.category_id,c.name,c.slug,c.parent_id,c.icon,c.sort_order,c.active,
          p.name AS parent_name FROM commerce.categories c LEFT JOIN commerce.categories p ON p.category_id=c.parent_id
          ORDER BY coalesce(p.sort_order,c.sort_order),p.name,c.sort_order,c.name""")).mappings().all()
    return [dict(row) for row in rows]


@router.post("/commerce/admin/categories")
def admin_create_category(body:CategoryWrite,request:Request):
    actor=_staff(request,"catalog:manage");slug=_slug(body.slug or body.name)
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.categories WHERE slug=:slug"),{"slug":slug}).first():
            raise HTTPException(409,"Slug danh mục đã tồn tại")
        if body.parent_id is not None and not conn.execute(text("SELECT 1 FROM commerce.categories WHERE category_id=:id AND active AND parent_id IS NULL"),{"id":body.parent_id}).first():
            raise HTTPException(422,"Danh mục cha không hợp lệ")
        row=conn.execute(text("""INSERT INTO commerce.categories(name,slug,description,parent_id,icon,sort_order,active)
          VALUES (:name,:slug,'',:parent,:icon,:sort,:active) RETURNING category_id"""),
          {"name":body.name.strip(),"slug":slug,"parent":body.parent_id,"icon":body.icon,"sort":body.sort_order,"active":body.active}).first()
    _audit(actor,"category_create",str(row[0]));return {"category_id":row[0],"slug":slug}


@router.put("/commerce/admin/categories/{category_id}")
def admin_update_category(category_id:int,body:CategoryWrite,request:Request):
    actor=_staff(request,"catalog:manage");slug=_slug(body.slug or body.name)
    with engine.begin() as conn:
        if not conn.execute(text("SELECT 1 FROM commerce.categories WHERE category_id=:id"),{"id":category_id}).first():
            raise HTTPException(404,"Không tìm thấy danh mục")
        if conn.execute(text("SELECT 1 FROM commerce.categories WHERE slug=:slug AND category_id<>:id"),{"slug":slug,"id":category_id}).first():
            raise HTTPException(409,"Slug danh mục đã tồn tại")
        if body.parent_id is not None:
            if body.parent_id==category_id or not conn.execute(text("SELECT 1 FROM commerce.categories WHERE category_id=:id AND active AND parent_id IS NULL"),{"id":body.parent_id}).first():
                raise HTTPException(422,"Danh mục cha không hợp lệ")
            descendant=conn.execute(text("""WITH RECURSIVE tree AS (
              SELECT category_id FROM commerce.categories WHERE category_id=:id
              UNION ALL SELECT c.category_id FROM commerce.categories c JOIN tree t ON c.parent_id=t.category_id)
              SELECT 1 FROM tree WHERE category_id=:parent"""),{"id":category_id,"parent":body.parent_id}).first()
            if descendant: raise HTTPException(409,"Không thể tạo quan hệ danh mục vòng")
        conn.execute(text("""UPDATE commerce.categories SET name=:name,slug=:slug,parent_id=:parent,icon=:icon,
          sort_order=:sort,active=:active WHERE category_id=:id"""),
          {"id":category_id,"name":body.name.strip(),"slug":slug,"parent":body.parent_id,
           "icon":body.icon,"sort":body.sort_order,"active":body.active})
    _audit(actor,"category_update",str(category_id));return {"ok":True}


@router.delete("/commerce/admin/categories/{category_id}")
def admin_archive_category(category_id:int,request:Request):
    actor=_staff(request,"catalog:manage")
    with engine.begin() as conn:
        result=conn.execute(text("UPDATE commerce.categories SET active=FALSE WHERE category_id=:id"),{"id":category_id})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy danh mục")
    _audit(actor,"category_archive",str(category_id));return {"ok":True}


@router.get("/commerce/admin/brands")
def admin_list_brands(request:Request):
    _staff(request,"catalog:view")
    with engine.connect() as conn:
        rows=conn.execute(text("SELECT brand_id,name,slug,logo_url,active FROM commerce.brands ORDER BY name")).mappings().all()
    return [dict(row) for row in rows]


@router.post("/commerce/admin/brands")
def admin_create_brand(body:BrandWrite,request:Request):
    actor=_staff(request,"catalog:manage");slug=_slug(body.slug or body.name)
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.brands WHERE slug=:slug OR name=:name"),{"slug":slug,"name":body.name.strip()}).first():
            raise HTTPException(409,"Tên hoặc slug thương hiệu đã tồn tại")
        row=conn.execute(text("""INSERT INTO commerce.brands(name,slug,logo_url,active)
          VALUES (:name,:slug,:logo,:active) RETURNING brand_id"""),
          {"name":body.name.strip(),"slug":slug,"logo":body.logo_url,"active":body.active}).first()
    _audit(actor,"brand_create",str(row[0]));return {"brand_id":row[0],"slug":slug}


@router.put("/commerce/admin/brands/{brand_id}")
def admin_update_brand(brand_id:int,body:BrandWrite,request:Request):
    actor=_staff(request,"catalog:manage");slug=_slug(body.slug or body.name)
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.brands WHERE (slug=:slug OR name=:name) AND brand_id<>:id"),
                        {"slug":slug,"name":body.name.strip(),"id":brand_id}).first():
            raise HTTPException(409,"Tên hoặc slug thương hiệu đã tồn tại")
        result=conn.execute(text("""UPDATE commerce.brands SET name=:name,slug=:slug,logo_url=:logo,active=:active
          WHERE brand_id=:id"""),{"id":brand_id,"name":body.name.strip(),"slug":slug,"logo":body.logo_url,"active":body.active})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy thương hiệu")
    _audit(actor,"brand_update",str(brand_id));return {"ok":True}


@router.delete("/commerce/admin/brands/{brand_id}")
def admin_archive_brand(brand_id:int,request:Request):
    actor=_staff(request,"catalog:manage")
    with engine.begin() as conn:
        result=conn.execute(text("UPDATE commerce.brands SET active=FALSE WHERE brand_id=:id"),{"id":brand_id})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy thương hiệu")
    _audit(actor,"brand_archive",str(brand_id));return {"ok":True}


@router.get("/commerce/admin/banners")
def admin_list_banners(request:Request):
    _staff(request,"promotions:view")
    with engine.connect() as conn:
        rows=conn.execute(text("SELECT * FROM commerce.banners ORDER BY position,sort_order,banner_id")).mappings().all()
    return [dict(row) for row in rows]


@router.post("/commerce/admin/banners")
def admin_create_banner(body:BannerWrite,request:Request):
    actor=_staff(request,"promotions:manage")
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.banners WHERE position=:position AND title=:title"),
                        {"position":body.position,"title":body.title.strip()}).first():
            raise HTTPException(409,"Banner cùng vị trí và tiêu đề đã tồn tại")
        row=conn.execute(text("""INSERT INTO commerce.banners(title,subtitle,image_url,link_url,position,sort_order,active,starts_at,ends_at)
          VALUES (:title,:subtitle,:image,:link,:position,:sort,:active,:starts,:ends) RETURNING banner_id"""),
          {"title":body.title.strip(),"subtitle":body.subtitle,"image":body.image_url,"link":body.link_url,
           "position":body.position,"sort":body.sort_order,"active":body.active,"starts":body.starts_at,"ends":body.ends_at}).first()
    _audit(actor,"banner_create",str(row[0]));return {"banner_id":row[0]}


@router.put("/commerce/admin/banners/{banner_id}")
def admin_update_banner(banner_id:int,body:BannerWrite,request:Request):
    actor=_staff(request,"promotions:manage")
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.banners WHERE position=:position AND title=:title AND banner_id<>:id"),
                        {"position":body.position,"title":body.title.strip(),"id":banner_id}).first():
            raise HTTPException(409,"Banner cùng vị trí và tiêu đề đã tồn tại")
        result=conn.execute(text("""UPDATE commerce.banners SET title=:title,subtitle=:subtitle,image_url=:image,
          link_url=:link,position=:position,sort_order=:sort,active=:active,starts_at=:starts,ends_at=:ends WHERE banner_id=:id"""),
          {"id":banner_id,"title":body.title.strip(),"subtitle":body.subtitle,"image":body.image_url,"link":body.link_url,
           "position":body.position,"sort":body.sort_order,"active":body.active,"starts":body.starts_at,"ends":body.ends_at})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy banner")
    _audit(actor,"banner_update",str(banner_id));return {"ok":True}


@router.delete("/commerce/admin/banners/{banner_id}")
def admin_delete_banner(banner_id:int,request:Request):
    actor=_staff(request,"promotions:manage")
    with engine.begin() as conn:
        result=conn.execute(text("DELETE FROM commerce.banners WHERE banner_id=:id"),{"id":banner_id})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy banner")
    _audit(actor,"banner_delete",str(banner_id));return {"ok":True}


@router.get("/commerce/admin/coupons")
def admin_list_coupons(request:Request):
    _staff(request,"promotions:view")
    with engine.connect() as conn:
        rows=conn.execute(text("SELECT * FROM commerce.coupons ORDER BY created_at DESC")).mappings().all()
    return [dict(row) for row in rows]


@router.post("/commerce/admin/coupons")
def admin_create_coupon(body:CouponWrite,request:Request):
    actor=_staff(request,"promotions:manage");coupon_id=str(uuid4())
    if body.discount_type=="percent" and body.discount_value>100: raise HTTPException(422,"Mức giảm phần trăm tối đa là 100")
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.coupons WHERE code=:code"),{"code":body.code}).first():
            raise HTTPException(409,"Mã coupon đã tồn tại")
        conn.execute(text("""INSERT INTO commerce.coupons(coupon_id,code,discount_type,discount_value,minimum_subtotal,
          max_discount,usage_limit,starts_at,ends_at,active) VALUES (:id,:code,:type,:value,:minimum,:maximum,:limit,:starts,:ends,:active)"""),
          {"id":coupon_id,"code":body.code,"type":body.discount_type,"value":body.discount_value,
           "minimum":body.minimum_subtotal,"maximum":body.max_discount,"limit":body.usage_limit,
           "starts":body.starts_at,"ends":body.ends_at,"active":body.active})
    _audit(actor,"coupon_create",body.code);return {"coupon_id":coupon_id}


@router.put("/commerce/admin/coupons/{coupon_id}")
def admin_update_coupon(coupon_id:str,body:CouponWrite,request:Request):
    actor=_staff(request,"promotions:manage")
    if body.discount_type=="percent" and body.discount_value>100: raise HTTPException(422,"Mức giảm phần trăm tối đa là 100")
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM commerce.coupons WHERE code=:code AND coupon_id<>:id"),
                        {"code":body.code,"id":coupon_id}).first():
            raise HTTPException(409,"Mã coupon đã tồn tại")
        result=conn.execute(text("""UPDATE commerce.coupons SET code=:code,discount_type=:type,discount_value=:value,
          minimum_subtotal=:minimum,max_discount=:maximum,usage_limit=:limit,starts_at=:starts,ends_at=:ends,
          active=:active,updated_at=now() WHERE coupon_id=:id"""),
          {"id":coupon_id,"code":body.code,"type":body.discount_type,"value":body.discount_value,
           "minimum":body.minimum_subtotal,"maximum":body.max_discount,"limit":body.usage_limit,
           "starts":body.starts_at,"ends":body.ends_at,"active":body.active})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy mã giảm giá")
    _audit(actor,"coupon_update",body.code);return {"ok":True}


@router.delete("/commerce/admin/coupons/{coupon_id}")
def admin_deactivate_coupon(coupon_id:str,request:Request):
    actor=_staff(request,"promotions:manage")
    with engine.begin() as conn:
        result=conn.execute(text("UPDATE commerce.coupons SET active=FALSE,updated_at=now() WHERE coupon_id=:id"),{"id":coupon_id})
        if result.rowcount==0: raise HTTPException(404,"Không tìm thấy mã giảm giá")
    _audit(actor,"coupon_deactivate",coupon_id);return {"ok":True}


@router.get("/commerce/admin/reviews")
def admin_list_reviews(request:Request):
    _staff(request,"reviews:view")
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT r.review_id,r.product_id::text,p.name AS product_name,r.customer_id::text,
          c.full_name AS customer_name,r.rating,r.title,r.body,r.active,r.created_at
          FROM commerce.reviews r JOIN commerce.products p USING(product_id)
          LEFT JOIN commerce.customers c USING(customer_id) ORDER BY r.created_at DESC LIMIT 500""")).mappings().all()
    return [dict(row) for row in rows]


def _refresh_product_rating(conn,product_id:str)->None:
    conn.execute(text("""UPDATE commerce.products p SET rating_avg=coalesce(x.avg_rating,0),rating_count=coalesce(x.count,0)
      FROM (SELECT product_id,avg(rating)::numeric(2,1) AS avg_rating,count(*)::int AS count
        FROM commerce.reviews WHERE product_id=:id AND active GROUP BY product_id) x WHERE p.product_id=x.product_id"""),{"id":product_id})
    conn.execute(text("""UPDATE commerce.products SET rating_avg=0,rating_count=0
      WHERE product_id=:id AND NOT EXISTS(SELECT 1 FROM commerce.reviews WHERE product_id=:id AND active)"""),{"id":product_id})


@router.patch("/commerce/admin/reviews/{review_id}")
def admin_moderate_review(review_id:int,body:ReviewModeration,request:Request):
    actor=_staff(request,"reviews:manage")
    with engine.begin() as conn:
        row=conn.execute(text("UPDATE commerce.reviews SET active=:active WHERE review_id=:id RETURNING product_id::text"),
          {"id":review_id,"active":body.active}).first()
        if not row: raise HTTPException(404,"Không tìm thấy đánh giá")
        _refresh_product_rating(conn,row[0])
    _audit(actor,"review_moderate",f"{review_id}:{body.active}");return {"ok":True}


@router.delete("/commerce/admin/reviews/{review_id}")
def admin_delete_review(review_id:int,request:Request):
    actor=_staff(request,"reviews:manage")
    with engine.begin() as conn:
        row=conn.execute(text("DELETE FROM commerce.reviews WHERE review_id=:id RETURNING product_id::text"),{"id":review_id}).first()
        if not row: raise HTTPException(404,"Không tìm thấy đánh giá")
        _refresh_product_rating(conn,row[0])
    _audit(actor,"review_delete",str(review_id));return {"ok":True}


@router.post("/commerce/admin/products")
def admin_create_product(body:ProductWrite,request:Request,background_tasks:BackgroundTasks):
    actor=_staff(request,"catalog:manage");product_id=str(uuid4());slug=_slug(body.name)
    if body.active and len(set((body.images or [])+([body.image_url] if body.image_url else [])))<4:
        raise HTTPException(422,"Chỉ bật bán khi sản phẩm có ít nhất 4 ảnh khác nhau trong gallery.")
    with engine.begin() as conn:
        if body.category_id is not None and not conn.execute(text("SELECT 1 FROM commerce.categories WHERE category_id=:id AND active"),{"id":body.category_id}).first():
            raise HTTPException(422,"Danh mục sản phẩm không tồn tại")
        if body.brand_id is not None and not conn.execute(text("SELECT 1 FROM commerce.brands WHERE brand_id=:id"),{"id":body.brand_id}).first():
            raise HTTPException(422,"Thương hiệu sản phẩm không tồn tại")
        base=slug;number=2
        while conn.execute(text("SELECT 1 FROM commerce.products WHERE slug=:s"),{"s":slug}).first():
            slug=f"{base}-{number}";number+=1
        conn.execute(text("""INSERT INTO commerce.products(product_id,category_id,name,slug,description,price,stock,image_url,active,
          brand_id,original_price,short_description,specs,tags,sold_count,rating_avg,rating_count,is_featured,sale_ends_at)
          VALUES (:id,:cat,:name,:slug,:desc,:price,:stock,:image,:active,:brand,:original,:short,:specs,:tags,
          :sold,:rating,:rating_count,:featured,:sale_ends)"""),
          {"id":product_id,"cat":body.category_id,"name":body.name.strip(),"slug":slug,"desc":body.description,
           "price":body.price,"stock":body.stock,"image":body.image_url,"active":body.active,
           "brand":body.brand_id,"original":body.original_price,"short":body.short_description,
           "specs":json.dumps(body.specs,ensure_ascii=False),"tags":body.tags,"sold":body.sold_count or 0,
           "rating":body.rating_avg if body.rating_avg is not None else 0,"rating_count":body.rating_count or 0,
           "featured":body.is_featured,"sale_ends":body.sale_ends_at})
        for image_order, image_url in enumerate(body.images or [], start=1):
            conn.execute(text("""INSERT INTO commerce.product_images(product_id,url,alt,sort_order)
              VALUES (:product,:url,:alt,:sort) ON CONFLICT(product_id,url) DO UPDATE SET alt=EXCLUDED.alt,sort_order=EXCLUDED.sort_order"""),
              {"product":product_id,"url":image_url,"alt":body.name.strip(),"sort":image_order})
    _audit(actor,"product_create",product_id)
    background_tasks.add_task(_background_embed_product,product_id)
    return {"product_id":product_id,"slug":slug}


@router.put("/commerce/admin/products/{product_id}")
def admin_update_product(product_id:str,body:ProductWrite,request:Request,background_tasks:BackgroundTasks):
    actor=_staff(request,"catalog:manage")
    with engine.begin() as conn:
        row=conn.execute(text("SELECT active FROM commerce.products WHERE product_id=:id"),{"id":product_id}).first()
        if not row: raise HTTPException(404,"Không tìm thấy sản phẩm")
        if body.category_id is not None and not conn.execute(text("SELECT 1 FROM commerce.categories WHERE category_id=:id AND active"),{"id":body.category_id}).first():
            raise HTTPException(422,"Danh mục sản phẩm không tồn tại")
        supplied=body.model_fields_set
        if body.brand_id is not None and not conn.execute(text("SELECT 1 FROM commerce.brands WHERE brand_id=:id"),{"id":body.brand_id}).first():
            raise HTTPException(422,"Thương hiệu sản phẩm không tồn tại")
        if body.active and not row[0]:
            gallery=body.images if "images" in supplied else conn.execute(
                text("SELECT url FROM commerce.product_images WHERE product_id=:id"),{"id":product_id}).scalars().all()
            if len(set((gallery or [])+([body.image_url] if body.image_url else [])))<4:
                raise HTTPException(422,"Chỉ bật bán khi sản phẩm có ít nhất 4 ảnh khác nhau trong gallery.")
        conn.execute(text("""UPDATE commerce.products SET category_id=:cat,name=:name,description=:desc,price=:price,
          stock=:stock,image_url=:image,active=:active,
          brand_id=CASE WHEN :has_brand THEN :brand ELSE brand_id END,
          original_price=CASE WHEN :has_original THEN :original ELSE original_price END,
          short_description=CASE WHEN :has_short THEN :short ELSE short_description END,
          specs=CASE WHEN :has_specs THEN CAST(:specs AS jsonb) ELSE specs END,
          tags=CASE WHEN :has_tags THEN :tags ELSE tags END,
          sold_count=CASE WHEN :has_sold THEN :sold ELSE sold_count END,
          rating_avg=CASE WHEN :has_rating THEN :rating ELSE rating_avg END,
          rating_count=CASE WHEN :has_rating_count THEN :rating_count ELSE rating_count END,
          is_featured=CASE WHEN :has_featured THEN :featured ELSE is_featured END,
          sale_ends_at=CASE WHEN :has_sale_ends THEN :sale_ends ELSE sale_ends_at END,
          embedding=NULL,embedding_model=NULL,embedding_updated_at=NULL,embedding_source_hash=NULL,
          updated_at=now() WHERE product_id=:id"""),
          {"id":product_id,"cat":body.category_id,"name":body.name.strip(),"desc":body.description,"price":body.price,
           "stock":body.stock,"image":body.image_url,"active":body.active,"brand":body.brand_id,
           "has_brand":"brand_id" in supplied,"original":body.original_price,"has_original":"original_price" in supplied,
           "short":body.short_description,"has_short":"short_description" in supplied,
           "specs":json.dumps(body.specs,ensure_ascii=False),"has_specs":"specs" in supplied,
           "tags":body.tags,"has_tags":"tags" in supplied,
           "sold":body.sold_count,"has_sold":"sold_count" in supplied,
           "rating":body.rating_avg,"has_rating":"rating_avg" in supplied,
           "rating_count":body.rating_count,"has_rating_count":"rating_count" in supplied,
           "featured":body.is_featured,"has_featured":"is_featured" in supplied,
           "sale_ends":body.sale_ends_at,"has_sale_ends":"sale_ends_at" in supplied})
        if "images" in supplied:
            wanted=list(dict.fromkeys(body.images or []))
            current_urls=conn.execute(text("SELECT url FROM commerce.product_images WHERE product_id=:product"),
                                      {"product":product_id}).scalars().all()
            for old_url in current_urls:
                if old_url not in wanted:
                    conn.execute(text("DELETE FROM commerce.product_images WHERE product_id=:product AND url=:url"),
                                 {"product":product_id,"url":old_url})
            for image_order, image_url in enumerate(body.images or [], start=1):
                conn.execute(text("""INSERT INTO commerce.product_images(product_id,url,alt,sort_order)
                  VALUES (:product,:url,:alt,:sort) ON CONFLICT(product_id,url) DO UPDATE SET alt=EXCLUDED.alt,sort_order=EXCLUDED.sort_order"""),
                  {"product":product_id,"url":image_url,"alt":body.name.strip(),"sort":image_order})
    _audit(actor,"product_update",product_id)
    background_tasks.add_task(_background_embed_product,product_id)
    return {"ok":True}


@router.get("/commerce/admin/orders")
def admin_orders(request:Request):
    _staff(request,"orders:view")
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT o.order_id::text,o.status,o.payment_status,o.payment_method,o.total::float AS total,
          o.created_at::text,o.shipping_name,o.shipping_phone,c.email FROM commerce.orders o JOIN commerce.customers c USING(customer_id)
          ORDER BY o.created_at DESC LIMIT 500""")).mappings().all()
    return [dict(row) for row in rows]


@router.patch("/commerce/admin/orders/{order_id}")
def admin_order_update(order_id:str,body:OrderStatusUpdate,request:Request):
    actor=_staff(request,"orders:manage")
    if body.status not in ORDER_STATES or (body.payment_status and body.payment_status not in PAYMENT_STATES):
        raise HTTPException(422,"Trạng thái đơn/thanh toán không hợp lệ")
    with engine.begin() as conn:
        old=conn.execute(text("SELECT status,payment_status FROM commerce.orders WHERE order_id=:id FOR UPDATE"),{"id":order_id}).first()
        if not old: raise HTTPException(404,"Không tìm thấy đơn hàng")
        transitions={"pending":{"confirmed","cancelled"},"confirmed":{"shipped","cancelled"},
                     "shipped":{"completed"},"completed":set(),"cancelled":set()}
        if body.status!=old[0] and body.status not in transitions[old[0]]:
            raise HTTPException(409,f"Không thể chuyển đơn từ {old[0]} sang {body.status}")
        payment=body.payment_status or old[1]
        if body.status=="cancelled" and payment=="paid":
            raise HTTPException(409,"Đơn đã thanh toán cần hoàn tiền trước khi hủy")
        if old[0]=="cancelled" and payment=="paid":
            raise HTTPException(409,"Đơn đã hủy không thể đánh dấu đã thanh toán")
        if body.status=="cancelled" and old[0]!="cancelled":
            conn.execute(text("""UPDATE commerce.products p SET stock=p.stock+i.quantity,updated_at=now()
              FROM commerce.order_items i WHERE i.order_id=:id AND i.product_id=p.product_id"""),{"id":order_id})
            _release_coupon(conn,order_id)
        conn.execute(text("UPDATE commerce.orders SET status=:s,payment_status=:p,updated_at=now() WHERE order_id=:id"),
          {"s":body.status,"p":payment,"id":order_id})
        conn.execute(text("UPDATE commerce.payments SET status=:p WHERE order_id=:id"),{"p":payment,"id":order_id})
        if body.status!=old[0]:
            conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,actor_id,note)
              VALUES (:id,:old,:new,'staff',:actor,'Cập nhật trạng thái bởi nhân viên')"""),
              {"id":order_id,"old":old[0],"new":body.status,"actor":actor})
    _audit(actor,"order_status_update",order_id+":"+body.status);return {"ok":True}


@router.get("/commerce/admin/customers")
def admin_customers(request:Request):
    _staff(request,"customers:view")
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT c.customer_id::text,c.email,c.full_name,c.phone,c.created_at::text,
          count(o.order_id) FILTER(WHERE o.status<>'cancelled') AS orders,
          coalesce(sum(o.total) FILTER(WHERE o.payment_status='paid'),0)::float AS revenue
          FROM commerce.customers c LEFT JOIN commerce.orders o USING(customer_id)
          GROUP BY c.customer_id ORDER BY c.created_at DESC LIMIT 500""")).mappings().all()
    return [dict(row) for row in rows]


def _audit(actor:str,action:str,target:str)->None:
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO audit_logs(actor,action,target,result) VALUES (:a,:x,:t,'success')"),
                     {"a":actor,"x":action,"t":target})
