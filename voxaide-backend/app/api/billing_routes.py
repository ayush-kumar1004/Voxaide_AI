import hashlib
import hmac
import os
import re

import requests
from firebase_admin import firestore
from flask import Blueprint, g, jsonify, request

from app.core.database import get_firestore_client
from app.core.security import require_auth, require_company_access

billing_bp = Blueprint("billing_bp", __name__, url_prefix="/api/billing")
PRICES = {
    "starter": {"INR": 249900, "USD": 2900},
    "growth": {"INR": 799900, "USD": 9900},
    "enterprise": {"INR": 2499900, "USD": 29900},
}
PLAN_QUOTAS = {
    "starter": {
        "plan_name": "Starter",
        "max_agents": 1,
        "max_call_minutes": 500,
        "custom_voices": False,
        "postgres_access": False,
        "priority_support": False
    },
    "growth": {
        "plan_name": "Growth",
        "max_agents": 5,
        "max_call_minutes": 2500,
        "custom_voices": True,
        "postgres_access": True,
        "priority_support": True
    },
    "enterprise": {
        "plan_name": "Enterprise",
        "max_agents": 25,
        "max_call_minutes": 10000,
        "custom_voices": True,
        "postgres_access": True,
        "priority_support": True
    }
}


def signed(secret, payload, signature):
    if not secret or not isinstance(signature, str) or not re.fullmatch("[0-9a-f]{64}", signature):
        return False
    return hmac.compare_digest(hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest(), signature)


def provider(method, path, **kwargs):
    auth = (os.getenv("RAZORPAY_KEY_ID"), os.getenv("RAZORPAY_KEY_SECRET"))
    if not all(auth):
        raise ValueError("Billing unavailable")
    response = requests.request(method, "https://api.razorpay.com/v1/" + path,
                                auth=auth, timeout=10, **kwargs)
    response.raise_for_status()
    return response.json()


@billing_bp.post("/razorpay/create-order")
@require_auth
@require_company_access()
def create_order():
    cid = g.company_id
    if g.company_role != "owner":
        return jsonify(error="Owner required"), 403
    data = request.get_json()
    plan, currency = data.get("plan_id"), data.get("currency")
    amount = PRICES.get(plan, {}).get(currency)
    if not amount:
        return jsonify(error="Invalid plan or currency"), 400
    db = get_firestore_client()
    if not db:
        return jsonify(error="Storage unavailable"), 503
    price = dict(amount=amount, currency=currency)
    try:
        order = provider("POST", "orders", json=price)
        oid = order["id"]
        if not re.fullmatch(r"order_[a-zA-Z0-9]+", oid):
            raise ValueError("Invalid provider order")
        db.collection("billing_orders").document(oid).create({
            **price, "company_id": cid, "plan_id": plan, "created_at": firestore.SERVER_TIMESTAMP
        })
    except (requests.RequestException, ValueError, KeyError):
        return jsonify(error="Checkout unavailable"), 503
    return jsonify(success=True, key_id=os.getenv("RAZORPAY_KEY_ID"), order_id=oid, **price)


@firestore.transactional
def activate(transaction, db, payment, cid):
    ref = db.collection("billing_orders").document(payment["order_id"])
    order = ref.get(transaction=transaction).to_dict()
    if not order or (cid is not None and order["company_id"] != cid):
        return False
    if any(payment.get(key) != order[key] for key in ("amount", "currency")):
        return False
    if order.get("payment_id"):
        return order["payment_id"] == payment["id"]
    company = db.collection("companies").document(order["company_id"])
    previous = (company.get(transaction=transaction).to_dict() or {}).get("subscription", {})
    transaction.update(ref, {"payment_id": payment["id"]})
    if not previous.get("ordered_at") or previous["ordered_at"] <= order["created_at"]:
        transaction.update(company, {"subscription": {
            "plan_id": order["plan_id"], "status": "active", "payment_id": payment["id"],
            "order_id": payment["order_id"], "ordered_at": order["created_at"],
            "activated_at": firestore.SERVER_TIMESTAMP
        }})
    return True


def settle(oid, pid, cid=None):
    if not (re.fullmatch(r"order_[a-zA-Z0-9]+", oid or "") and
            re.fullmatch(r"pay_[a-zA-Z0-9]+", pid or "")):
        return jsonify(error="Invalid payment identifiers"), 400
    db = get_firestore_client()
    if not db:
        return jsonify(error="Storage unavailable"), 503
    try:
        payment = provider("GET", "payments/" + pid)
    except (ValueError, requests.RequestException):
        return jsonify(error="Verification unavailable"), 503
    if (payment.get("id") != pid or payment.get("order_id") != oid
            or payment.get("status") != "captured" or payment.get("amount_refunded", 0)
            or not activate(db.transaction(), db, payment, cid)):
        return jsonify(error="Payment not confirmed"), 409
    return jsonify(success=True, status="active" if cid else "received")


@billing_bp.post("/razorpay/verify-payment")
@require_auth
@require_company_access()
def verify_payment():
    data = request.get_json()
    oid, pid = data.get("razorpay_order_id"), data.get("razorpay_payment_id")
    if not signed(os.getenv("RAZORPAY_KEY_SECRET"), f"{oid}|{pid}".encode(), data.get("razorpay_signature")):
        return jsonify(error="Payment verification failed"), 400
    return settle(oid, pid, g.company_id)


@billing_bp.post("/webhook/razorpay")
def webhook():
    if not signed(os.getenv("RAZORPAY_WEBHOOK_SECRET"), request.get_data(),
                  request.headers.get("X-Razorpay-Signature")):
        return jsonify(error="Webhook verification failed"), 403
    data = request.get_json()
    if data.get("event") not in ("payment.captured", "order.paid"):
        return jsonify(status="ignored")
    payment = data.get("payload", {}).get("payment", {}).get("entity", {})
    return settle(payment.get("order_id"), payment.get("id"))


def subscription(company_id):
    db = get_firestore_client()
    if db:
        company = db.collection("companies").document(company_id).get().to_dict() or {}
    else:
        from app.services.company_service import company_service
        company = company_service._companies_mem.get(company_id, {})
    sub = company.get("subscription") or {}
    plan = sub.get("plan_id") if sub.get("status") == "active" else "starter"
    if plan not in PLAN_QUOTAS:
        plan = "starter"
    return sub, plan, PLAN_QUOTAS[plan]


@billing_bp.route("/companies/<company_id>/quota", methods=["GET"])
@require_auth
@require_company_access()
def get_company_quota(company_id: str):
    """
    Returns current plan tier, quota limits, and usage metrics for the company.
    """
    from app.services.company_service import company_service
    from app.services.telephony_service import telephony_service

    sub, plan_id, quota = subscription(company_id)

    agents = company_service.list_agents(company_id)
    calls = telephony_service.list_call_logs(company_id)
    total_seconds = sum(c.get("duration_seconds", 0) for c in calls)
    used_minutes = round(total_seconds / 60, 1)

    return jsonify({
        "success": True,
        "company_id": company_id,
        "plan_id": plan_id,
        "plan_name": quota["plan_name"],
        "status": sub.get("status", "trial"),
        "quotas": {
            "max_agents": quota["max_agents"],
            "agents_used": len(agents),
            "max_call_minutes": quota["max_call_minutes"],
            "call_minutes_used": used_minutes,
            "custom_voices": quota["custom_voices"],
            "postgres_access": quota["postgres_access"],
            "priority_support": quota["priority_support"]
        }
    }), 200
