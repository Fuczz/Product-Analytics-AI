"""Local MoMo sandbox signature, session URL, settlement, and idempotency checks.

Uses a mocked create-payment HTTP response and one fully scoped temporary DB order;
it never calls the real MoMo service or retains the test records.
"""
from __future__ import annotations

import os
import secrets
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from fastapi.testclient import TestClient

from app.db import engine
from app import store
from app.main import app


def check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)
    print("PASS:", label, flush=True)


def run() -> None:
    env_keys = ("MOMO_PARTNER_CODE", "MOMO_ACCESS_KEY", "MOMO_SECRET_KEY", "MOMO_API_URL",
                "MOMO_REDIRECT_URL", "MOMO_IPN_URL")
    old_env = {key: os.environ.get(key) for key in env_keys}
    os.environ.update({"MOMO_PARTNER_CODE":"TESTPARTNER", "MOMO_ACCESS_KEY":"test-access",
      "MOMO_SECRET_KEY":"local-only-secret", "MOMO_API_URL":"https://test-payment.momo.vn/v2/gateway/api/create",
      "MOMO_REDIRECT_URL":"http://localhost:8000/shop/payment/momo/return",
      "MOMO_IPN_URL":"https://demo.example.invalid/payments/momo/ipn"})
    order_id, request_id = str(uuid4()), str(uuid4())
    seen: dict = {}
    def fake_post(url, *, json, timeout):
        seen.update(json)
        result={"partnerCode":json["partnerCode"],"requestId":json["requestId"],
          "orderId":json["orderId"],"amount":json["amount"],"resultCode":0,
          "payUrl":"https://test-payment.momo.vn/v2/gateway/pay?test=1"}
        return SimpleNamespace(raise_for_status=lambda:None,json=lambda:result)

    temporary_customer = f"momo-smoke-{secrets.token_hex(5)}@example.invalid"
    customer_id, anonymous_id, session_id = str(uuid4()), str(uuid4()), str(uuid4())
    created_order = False
    try:
        with patch("app.store.httpx.post", side_effect=fake_post):
            pay_url=store._momo_payment_url(order_id,request_id,Decimal("1000"))
        check(pay_url.startswith("https://test-payment.momo.vn/"),"create-payment request accepts only official HTTPS sandbox pay URL")
        check(seen.get("requestType")=="captureWallet" and seen.get("amount")=="1000"
              and len(seen.get("signature",""))==64,"MoMo create request contains wallet flow, VND amount and HMAC-SHA256")

        created_order=True
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO commerce.customers(customer_id,email,password_hash,full_name)
              VALUES (:id,:email,'disabled$smoke','MoMo callback smoke')"""),{"id":customer_id,"email":temporary_customer})
            conn.execute(text("""INSERT INTO analytics.identities(anonymous_id,customer_id)
              VALUES (:anon,:customer)"""),{"anon":anonymous_id,"customer":customer_id})
            conn.execute(text("""INSERT INTO analytics.sessions(session_id,anonymous_id,customer_id,started_at,ended_at,source)
              VALUES (:session,:anon,:customer,now(),now(),'momo_smoke')"""),
              {"session":session_id,"anon":anonymous_id,"customer":customer_id})
            conn.execute(text("""INSERT INTO commerce.orders(order_id,customer_id,status,payment_method,payment_status,
              subtotal,shipping_fee,total,shipping_name,shipping_phone,shipping_address,analytics_anon_id,analytics_session_id)
              VALUES (:order,:customer,'pending','momo','pending',1000,0,1000,'Smoke','0000000000','Local smoke address',:anon,:session)"""),
              {"order":order_id,"customer":customer_id,"anon":anonymous_id,"session":session_id})
            conn.execute(text("""INSERT INTO commerce.payments(payment_id,order_id,provider,provider_reference,amount,status)
              VALUES (:payment,:order,'momo',:request,1000,'pending')"""),
              {"payment":str(uuid4()),"order":order_id,"request":request_id})
        callback={"amount":"1000","callbackToken":"","extraData":"","message":"Successful.",
          "orderId":order_id,"orderInfo":f"Thanh toan don hang {order_id[:8]}","orderType":"momo_wallet",
          "partnerCode":"TESTPARTNER","payType":"qr","requestId":request_id,
          "responseTime":"1760000000000","resultCode":"0","transId":"123456"}
        callback["signature"]=store._momo_result_signature(callback)
        with TestClient(app) as client:
            response=client.post("/payments/momo/ipn",json=callback)
            check(response.status_code==204,"signed MoMo IPN reaches route and is acknowledged")
            duplicate=client.post("/payments/momo/ipn",json=callback)
            check(duplicate.status_code==204,"duplicate MoMo IPN is idempotent")
            tampered={**callback,"amount":"1001"}
            rejected=client.post("/payments/momo/ipn",json=tampered)
            check(rejected.status_code==400,"tampered MoMo callback signature is rejected")
            returned=client.get("/shop/payment/momo/return",params=callback,follow_redirects=False)
            check(returned.status_code==303 and f"/shop/orders/{order_id}?payment=returned" in returned.headers.get("location",""),
                  "browser return verifies callback and redirects to the scoped order")
        with engine.connect() as conn:
            state=conn.execute(text("SELECT payment_status FROM commerce.orders WHERE order_id=:id"),{"id":order_id}).scalar_one()
            event_count=conn.execute(text("""SELECT count(*) FROM analytics.events WHERE session_id=:sid
              AND properties->>'order_id'=:id"""),{"sid":session_id,"id":order_id}).scalar_one()
        check(state=="paid" and event_count==1,"successful callback emits exactly one purchase event")
    finally:
        if created_order:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM analytics.events WHERE session_id=:id"),{"id":session_id})
                conn.execute(text("DELETE FROM commerce.orders WHERE order_id=:id"),{"id":order_id})
                conn.execute(text("DELETE FROM analytics.sessions WHERE session_id=:id"),{"id":session_id})
                conn.execute(text("DELETE FROM analytics.identities WHERE anonymous_id=:id"),{"id":anonymous_id})
                conn.execute(text("DELETE FROM commerce.customers WHERE customer_id=:id"),{"id":customer_id})
        for key,value in old_env.items():
            if value is None: os.environ.pop(key,None)
            else: os.environ[key]=value
        print("CLEANUP: scoped MoMo smoke order/customer/session/event removed",flush=True)


if __name__=="__main__":
    run()
