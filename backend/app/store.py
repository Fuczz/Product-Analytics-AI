"""Server-rendered Python storefront and commerce admin APIs."""
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import text

from .db import engine
from .schemas import CustomerLogin, CustomerRegister, EventIn, OrderStatusUpdate, ProductWrite

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
SECRET = __import__("os").getenv("JWT_SECRET", "dev-secret-change-me")
COOKIE_AGE = 60 * 60 * 24 * 14
ORDER_STATES = {"pending", "confirmed", "shipped", "completed", "cancelled"}
PAYMENT_STATES = {"pending", "paid", "failed", "refunded"}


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
    with engine.begin() as conn:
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
           "t":now,"p":json.dumps(properties or {})})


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
    response = templates.TemplateResponse(request, template, {"request":request,"customer_id":customer_id,
      "cart_count":_cart_count(request), "layout_categories":layout_categories, **page_context}, status_code=status_code)
    response.set_cookie("shop_visitor",anonymous_id,max_age=COOKIE_AGE,samesite="lax",httponly=False)
    response.set_cookie("shop_session",session_id,max_age=1800,samesite="lax",httponly=True)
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


def _get_cart(conn, owner_key: str, customer_id: str | None, create: bool = True) -> str | None:
    row = conn.execute(text("SELECT cart_id FROM commerce.carts WHERE owner_key=:k"),{"k":owner_key}).first()
    if row:
        return str(row[0])
    if not create:
        return None
    cart = str(uuid4())
    conn.execute(text("INSERT INTO commerce.carts(cart_id,owner_key,customer_id) VALUES (:id,:k,:c)"),
                 {"id":cart,"k":owner_key,"c":customer_id})
    return cart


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
def shop_home(request: Request, category: str | None = None, q: str | None = None):
    with engine.connect() as conn:
        categories = conn.execute(text("SELECT category_id,name,slug,parent_id,icon,sort_order FROM commerce.categories WHERE active ORDER BY sort_order,name")).mappings().all()
        products = conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.description,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,p.rating_avg::float AS rating_avg,
          p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,b.name AS brand,c.name AS category
          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
          LEFT JOIN commerce.brands b USING(brand_id)
          WHERE p.active AND (:category IS NULL OR EXISTS (
            SELECT 1 FROM commerce.categories selected WHERE selected.slug=:category
              AND (selected.category_id=c.category_id OR selected.category_id=c.parent_id)))
            AND (:q IS NULL OR p.name ILIKE '%'||:q||'%')
          ORDER BY p.created_at DESC LIMIT 100"""),{"category":category,"q":q}).mappings().all()
    if category:
        aid,sid=_visitor(request);_track(aid,sid,"view_category",_buyer_id(request),{"category":category})
    if q and q.strip():
        aid,sid=_visitor(request);_track(aid,sid,"search",_buyer_id(request),{"has_query":True})
    return _page(request,"home.html",{"products":products,"categories":categories,"selected_category":category,"search":q or ""})


@router.get("/shop/pages/{slug}", response_class=HTMLResponse, include_in_schema=False)
def shop_policy_page(request: Request, slug: str):
    page = POLICY_PAGES.get(slug)
    if page is None:
        raise HTTPException(404, "Không tìm thấy trang")
    anonymous_id, session_id = _visitor(request)
    _track(anonymous_id, session_id, "page_view", _buyer_id(request), {"page":f"policy:{slug}"})
    return _page(request, "policy.html", {"page":page, "policy_slug":slug})


@router.get("/shop/products/{slug}",response_class=HTMLResponse,include_in_schema=False)
def product_page(request:Request,slug:str):
    with engine.connect() as conn:
        product=conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.description,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,p.rating_avg::float AS rating_avg,
          p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,p.sale_ends_at,b.name AS brand,
          c.name AS category,c.slug AS category_slug FROM commerce.products p
          LEFT JOIN commerce.categories c USING(category_id) LEFT JOIN commerce.brands b USING(brand_id)
          WHERE p.slug=:slug AND p.active"""),{"slug":slug}).mappings().first()
    if not product: raise HTTPException(404,"Không tìm thấy sản phẩm")
    aid,sid=_visitor(request);_track(aid,sid,"view_product",_buyer_id(request),{"product_id":product["product_id"],"slug":slug})
    return _page(request,"product.html",{"product":product})


@router.post("/shop/cart/add/{product_id}",include_in_schema=False)
def cart_add(request:Request,product_id:str,quantity:int=Form(1)):
    if quantity<1 or quantity>99: raise HTTPException(422,"Số lượng phải từ 1 đến 99")
    owner,customer=_cart_key(request)
    with engine.begin() as conn:
        product=conn.execute(text("SELECT product_id,stock,name FROM commerce.products WHERE product_id=:id AND active FOR UPDATE"),{"id":product_id}).first()
        if not product: raise HTTPException(404,"Sản phẩm không tồn tại")
        cart=_get_cart(conn,owner,customer)
        row=conn.execute(text("SELECT quantity FROM commerce.cart_items WHERE cart_id=:c AND product_id=:p"),{"c":cart,"p":product_id}).first()
        if (row[0] if row else 0)+quantity>product[1]: raise HTTPException(409,"Số lượng vượt tồn kho")
        conn.execute(text("""INSERT INTO commerce.cart_items(cart_id,product_id,quantity) VALUES (:c,:p,:q)
          ON CONFLICT(cart_id,product_id) DO UPDATE SET quantity=commerce.cart_items.quantity+EXCLUDED.quantity"""),
          {"c":cart,"p":product_id,"q":quantity})
    aid,sid=_visitor(request);_track(aid,sid,"add_to_cart",customer,{"product_id":product_id,"quantity":quantity})
    response=RedirectResponse("/shop/cart",status_code=303);response.set_cookie("shop_visitor",aid,max_age=COOKIE_AGE,samesite="lax")
    return response


@router.get("/shop/cart",response_class=HTMLResponse,include_in_schema=False)
def cart_page(request:Request):
    owner,_=_cart_key(request)
    with engine.connect() as conn:
        items=conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.price::float AS price,p.stock,p.image_url,i.quantity,
          (p.price*i.quantity)::float AS line_total FROM commerce.carts c JOIN commerce.cart_items i USING(cart_id)
          JOIN commerce.products p USING(product_id) WHERE c.owner_key=:owner ORDER BY p.name"""),{"owner":owner}).mappings().all()
    subtotal=sum(Decimal(str(i["line_total"])) for i in items)
    aid,sid=_visitor(request);_track(aid,sid,"page_view",_buyer_id(request),{"page":"cart"})
    return _page(request,"cart.html",{"items":items,"subtotal":float(subtotal)})


@router.post("/shop/cart/update",include_in_schema=False)
def cart_update(request:Request,product_id:str=Form(...),quantity:int=Form(...)):
    owner,_=_cart_key(request)
    with engine.begin() as conn:
        cart=_get_cart(conn,owner,_buyer_id(request),False)
        if not cart: return RedirectResponse("/shop/cart",status_code=303)
        if quantity<=0:
            conn.execute(text("DELETE FROM commerce.cart_items WHERE cart_id=:c AND product_id=:p"),{"c":cart,"p":product_id})
            event="remove_from_cart"
        else:
            stock=conn.execute(text("SELECT stock FROM commerce.products WHERE product_id=:p AND active"),{"p":product_id}).scalar()
            if stock is None: raise HTTPException(404,"Không tìm thấy sản phẩm")
            if quantity>stock: raise HTTPException(409,"Số lượng vượt tồn kho")
            conn.execute(text("UPDATE commerce.cart_items SET quantity=:q WHERE cart_id=:c AND product_id=:p"),{"q":quantity,"c":cart,"p":product_id})
            event="add_to_cart"
    aid,sid=_visitor(request);_track(aid,sid,event,_buyer_id(request),{"product_id":product_id,"quantity":quantity})
    return RedirectResponse("/shop/cart",status_code=303)


@router.get("/shop/register",response_class=HTMLResponse,include_in_schema=False)
def register_page(request:Request): return _page(request,"account.html",{"mode":"register","error":None})


@router.post("/shop/register",include_in_schema=False)
def register(request:Request,email:str=Form(...),password:str=Form(...),full_name:str=Form(...),phone:str=Form("")):
    email=email.strip().lower();full_name=full_name.strip()
    if len(password)<8 or "@" not in email or len(full_name)<2:
        return _page(request,"account.html",{"mode":"register","error":"Vui lòng nhập email hợp lệ, tên và mật khẩu ít nhất 8 ký tự."},400)
    customer=str(uuid4());aid,_=_visitor(request)
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO commerce.customers(customer_id,email,password_hash,full_name,phone) VALUES (:id,:e,:p,:n,:phone)"),
              {"id":customer,"e":email,"p":_password_hash(password),"n":full_name,"phone":phone.strip() or None})
            _merge_cart(conn,aid,customer)
    except Exception as exc:
        if "unique" in str(exc).lower(): return _page(request,"account.html",{"mode":"register","error":"Email đã được sử dụng."},409)
        raise
    token=jwt.encode({"sub":customer,"scope":"buyer","exp":datetime.now(timezone.utc)+timedelta(days=14)},SECRET,algorithm="HS256")
    _track(aid,_visitor(request)[1],"sign_up",customer)
    response=RedirectResponse("/shop",status_code=303);response.set_cookie("buyer_token",token,max_age=COOKIE_AGE,httponly=True,samesite="lax")
    response.set_cookie("shop_visitor",aid,max_age=COOKIE_AGE,samesite="lax")
    return response


@router.get("/shop/login",response_class=HTMLResponse,include_in_schema=False)
def login_page(request:Request,next:str="/shop"): return _page(request,"account.html",{"mode":"login","error":None,"next":next})


@router.post("/shop/login",include_in_schema=False)
def login(request:Request,email:str=Form(...),password:str=Form(...),next:str=Form("/shop")):
    with engine.connect() as conn:
        row=conn.execute(text("SELECT customer_id::text,password_hash,active FROM commerce.customers WHERE email=:e"),{"e":email.strip().lower()}).first()
    if not row or not row[2] or not _password_ok(password,row[1]):
        return _page(request,"account.html",{"mode":"login","error":"Email hoặc mật khẩu không đúng.","next":next},401)
    aid,sid=_visitor(request)
    with engine.begin() as conn: _merge_cart(conn,aid,row[0])
    _track(aid,sid,"login",row[0])
    target=next if next.startswith("/shop") else "/shop"
    token=jwt.encode({"sub":row[0],"scope":"buyer","exp":datetime.now(timezone.utc)+timedelta(days=14)},SECRET,algorithm="HS256")
    response=RedirectResponse(target,status_code=303);response.set_cookie("buyer_token",token,max_age=COOKIE_AGE,httponly=True,samesite="lax")
    response.set_cookie("shop_visitor",aid,max_age=COOKIE_AGE,samesite="lax")
    return response


@router.post("/shop/logout",include_in_schema=False)
def shop_logout():
    response=RedirectResponse("/shop",status_code=303);response.delete_cookie("buyer_token");return response


@router.get("/shop/checkout",response_class=HTMLResponse,include_in_schema=False)
def checkout_page(request:Request):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
    owner,_=_cart_key(request)
    with engine.connect() as conn:
        profile=conn.execute(text("SELECT full_name,email,phone FROM commerce.customers WHERE customer_id=:id"),{"id":customer}).mappings().first()
        items=conn.execute(text("""SELECT p.name,p.price::float AS price,i.quantity,(p.price*i.quantity)::float AS line_total
          FROM commerce.carts c JOIN commerce.cart_items i USING(cart_id) JOIN commerce.products p USING(product_id)
          WHERE c.owner_key=:owner AND p.active"""),{"owner":owner}).mappings().all()
    if not items: return RedirectResponse("/shop/cart",status_code=303)
    subtotal=sum(float(i["line_total"]) for i in items)
    aid,sid=_visitor(request);_track(aid,sid,"begin_checkout",customer)
    return _page(request,"checkout.html",{"profile":profile,"items":items,"subtotal":subtotal,"shipping":0,"total":subtotal,"error":None})


@router.post("/shop/checkout",include_in_schema=False)
def checkout(request:Request,shipping_name:str=Form(...),shipping_phone:str=Form(...),shipping_address:str=Form(...),note:str=Form("")):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/checkout",status_code=303)
    if len(shipping_name.strip())<2 or len(shipping_phone.strip())<8 or len(shipping_address.strip())<8:
        raise HTTPException(422,"Tên người nhận, số điện thoại hoặc địa chỉ chưa hợp lệ")
    owner,_=_cart_key(request);order_id=str(uuid4());payment_id=str(uuid4())
    aid,sid=_visitor(request)
    try:
        with engine.begin() as conn:
            items=conn.execute(text("""SELECT p.product_id,p.name,p.price,p.stock,i.quantity FROM commerce.carts c
             JOIN commerce.cart_items i USING(cart_id) JOIN commerce.products p USING(product_id)
             WHERE c.owner_key=:owner AND p.active FOR UPDATE OF p"""),{"owner":owner}).all()
            if not items: raise HTTPException(409,"Giỏ hàng đang trống")
            for item in items:
                if item[4]>item[3]: raise HTTPException(409,f"Tồn kho không đủ cho {item[1]}")
            subtotal=sum((Decimal(item[2])*item[4] for item in items),Decimal("0"));shipping=Decimal("0");total=subtotal+shipping
            conn.execute(text("""INSERT INTO commerce.orders(order_id,customer_id,status,payment_method,payment_status,subtotal,shipping_fee,total,
              shipping_name,shipping_phone,shipping_address,note) VALUES (:id,:c,'pending','cod','pending',:sub,:ship,:total,:name,:phone,:addr,:note)"""),
              {"id":order_id,"c":customer,"sub":subtotal,"ship":shipping,"total":total,"name":shipping_name.strip(),
               "phone":shipping_phone.strip(),"addr":shipping_address.strip(),"note":note.strip()})
            for item in items:
                conn.execute(text("""INSERT INTO commerce.order_items(order_id,product_id,product_name,unit_price,quantity,line_total)
                  VALUES (:o,:p,:n,:price,:q,:line)"""),{"o":order_id,"p":item[0],"n":item[1],"price":item[2],"q":item[4],"line":Decimal(item[2])*item[4]})
                conn.execute(text("UPDATE commerce.products SET stock=stock-:q,updated_at=now() WHERE product_id=:p"),{"q":item[4],"p":item[0]})
            conn.execute(text("INSERT INTO commerce.payments(payment_id,order_id,provider,amount,status) VALUES (:p,:o,'cod',:a,'pending')"),
              {"p":payment_id,"o":order_id,"a":total})
            conn.execute(text("DELETE FROM commerce.cart_items WHERE cart_id IN (SELECT cart_id FROM commerce.carts WHERE owner_key=:owner)"),{"owner":owner})
            conn.execute(text("UPDATE commerce.carts SET updated_at=now() WHERE owner_key=:owner"),{"owner":owner})
        _track(aid,sid,"purchase",customer,{"order_id":order_id,"value":float(total),"currency":"VND"})
    except HTTPException as exc:
        return _page(request,"checkout.html",{"profile":{"full_name":shipping_name,"phone":shipping_phone},"items":[],"subtotal":0,"shipping":0,"total":0,"error":exc.detail},exc.status_code)
    return RedirectResponse(f"/shop/orders/{order_id}",status_code=303)


@router.get("/shop/orders",response_class=HTMLResponse,include_in_schema=False)
def my_orders(request:Request):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/orders",status_code=303)
    with engine.connect() as conn:
        orders=conn.execute(text("SELECT order_id::text,status,payment_status,total::float AS total,created_at::text FROM commerce.orders WHERE customer_id=:c ORDER BY created_at DESC"),{"c":customer}).mappings().all()
    return _page(request,"orders.html",{"orders":orders,"detail":None})


@router.get("/shop/orders/{order_id}",response_class=HTMLResponse,include_in_schema=False)
def order_detail(request:Request,order_id:str):
    customer=_buyer_id(request)
    if not customer: return RedirectResponse("/shop/login?next=/shop/orders",status_code=303)
    with engine.connect() as conn:
        order=conn.execute(text("SELECT order_id::text,status,payment_status,total::float AS total,created_at::text,shipping_address FROM commerce.orders WHERE order_id=:id AND customer_id=:c"),{"id":order_id,"c":customer}).mappings().first()
        if not order: raise HTTPException(404,"Không tìm thấy đơn hàng")
        items=conn.execute(text("SELECT product_name,unit_price::float AS unit_price,quantity,line_total::float AS line_total FROM commerce.order_items WHERE order_id=:id"),{"id":order_id}).mappings().all()
    return _page(request,"orders.html",{"orders":[],"detail":{"order":order,"items":items}})


def _staff(request:Request,permission:str)->str:
    header=request.headers.get("authorization","")
    if not header.lower().startswith("bearer "): raise HTTPException(401,"Cần đăng nhập quản trị")
    try: payload=jwt.decode(header[7:],SECRET,algorithms=["HS256"]);username=payload["sub"]
    except (jwt.PyJWTError,KeyError): raise HTTPException(401,"Token không hợp lệ")
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT u.active,r.permissions FROM app_users u JOIN app_roles r ON r.name=u.role WHERE u.username=:u"""),{"u":username}).first()
    if not row or not row[0]: raise HTTPException(401,"Tài khoản quản trị không hoạt động")
    if permission not in row[1]: raise HTTPException(403,f"Thiếu quyền {permission}")
    return username


def _slug(name:str)->str:
    slug=re.sub(r"[^a-z0-9]+","-",name.lower()).strip("-")
    return slug or secrets.token_hex(4)


@router.get("/commerce/admin/products")
def admin_products(request:Request):
    _staff(request,"catalog:view")
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.category_id,p.description,p.price::float AS price,
          p.brand_id,p.original_price::float AS original_price,p.short_description,p.specs,p.tags,p.sold_count,
          p.rating_avg::float AS rating_avg,p.rating_count,p.is_featured,p.sale_ends_at,p.stock,p.image_url,p.active,
          b.name AS brand FROM commerce.products p LEFT JOIN commerce.brands b USING(brand_id) ORDER BY p.created_at DESC""")).mappings().all()
    return [dict(row) for row in rows]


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
        rows=conn.execute(text("SELECT brand_id,name,slug,logo_url FROM commerce.brands ORDER BY name")).mappings().all()
    return [dict(row) for row in rows]


@router.post("/commerce/admin/products")
def admin_create_product(body:ProductWrite,request:Request):
    actor=_staff(request,"catalog:manage");product_id=str(uuid4());slug=_slug(body.name)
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
    return {"product_id":product_id,"slug":slug}


@router.put("/commerce/admin/products/{product_id}")
def admin_update_product(product_id:str,body:ProductWrite,request:Request):
    actor=_staff(request,"catalog:manage")
    with engine.begin() as conn:
        row=conn.execute(text("SELECT 1 FROM commerce.products WHERE product_id=:id"),{"id":product_id}).first()
        if not row: raise HTTPException(404,"Không tìm thấy sản phẩm")
        if body.category_id is not None and not conn.execute(text("SELECT 1 FROM commerce.categories WHERE category_id=:id AND active"),{"id":body.category_id}).first():
            raise HTTPException(422,"Danh mục sản phẩm không tồn tại")
        supplied=body.model_fields_set
        if body.brand_id is not None and not conn.execute(text("SELECT 1 FROM commerce.brands WHERE brand_id=:id"),{"id":body.brand_id}).first():
            raise HTTPException(422,"Thương hiệu sản phẩm không tồn tại")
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
            for image_order, image_url in enumerate(body.images or [], start=1):
                conn.execute(text("""INSERT INTO commerce.product_images(product_id,url,alt,sort_order)
                  VALUES (:product,:url,:alt,:sort) ON CONFLICT(product_id,url) DO UPDATE SET alt=EXCLUDED.alt,sort_order=EXCLUDED.sort_order"""),
                  {"product":product_id,"url":image_url,"alt":body.name.strip(),"sort":image_order})
    _audit(actor,"product_update",product_id);return {"ok":True}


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
        conn.execute(text("UPDATE commerce.orders SET status=:s,payment_status=:p,updated_at=now() WHERE order_id=:id"),
          {"s":body.status,"p":payment,"id":order_id})
        conn.execute(text("UPDATE commerce.payments SET status=:p WHERE order_id=:id"),{"p":payment,"id":order_id})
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
