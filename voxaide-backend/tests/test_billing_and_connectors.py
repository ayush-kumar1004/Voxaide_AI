import pytest
from app import create_app

@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client

OWNER = {"Authorization": "Bearer fixture:user_demo_company"}


def test_checkout_requires_storage(client):
    response = client.post("/api/billing/razorpay/create-order", headers=OWNER, json={
        "company_id": "demo_company", "plan_id": "growth", "currency": "INR"
    })
    assert response.status_code == 503


def test_simulation_cannot_activate_plan(client):
    response = client.post("/api/billing/razorpay/verify-payment", headers=OWNER, json={
        "company_id": "demo_company", "razorpay_order_id": "order_sim_123",
        "razorpay_payment_id": "pay_sim_123", "razorpay_signature": "mock_sig"
    })
    assert response.status_code == 400


def test_postgres_connector_get_empty(client):
    res = client.get("/api/companies/demo_company/connectors/postgres", headers=OWNER)
    assert res.status_code == 200
    assert res.get_json()["connected"] is False


def test_postgres_safe_query_guardrails():
    from app.services.db_connector_service import postgres_service
    # Test rejection of non-SELECT statements
    res_drop = postgres_service.execute_safe_query({}, "DROP TABLE users;")
    assert res_drop["success"] is False
    assert "Security violation" in res_drop["error"]

    res_insert = postgres_service.execute_safe_query({}, "INSERT INTO users VALUES ('hacker');")
    assert res_insert["success"] is False
    assert "Security violation" in res_insert["error"]
