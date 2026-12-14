"""Security, RBAC, PII masking, SQL guardrail, and prompt-injection tests."""

from ridewise_assist import db
from ridewise_assist.config import normalize_city
from ridewise_assist.security import (
    SessionContext,
    UserRole,
    sanitize_untrusted_text,
    validate_support_sql,
)


def test_customer_cannot_access_other_customer_or_support_sql():
    cust_session = SessionContext(
        session_id="s1", role=UserRole.CUSTOMER, customer_id="CUST0001"
    )
    # B-0002 belongs to CUST0003
    res = db.get_booking_details(cust_session, "B-0002")
    assert "error" in res and "ACCESS_DENIED" in res["error"]

    # Customer cannot view CUST0002 profile
    prof = db.get_customer_overview(cust_session, target_customer_id="CUST0002")
    assert "error" in prof and "ACCESS_DENIED" in prof["error"]

    # Customer cannot run arbitrary SQL
    sql_res = db.execute_support_sql(cust_session, "SELECT COUNT(*) FROM customers")
    assert "error" in sql_res and "ACCESS_DENIED" in sql_res["error"]


def test_prompt_injection_stripped_from_damage_reports():
    agent_session = SessionContext(session_id="s2", role=UserRole.SUPPORT_AGENT)
    d1 = db.get_booking_details(agent_session, "B-0412")
    desc1 = d1["damage_reports"][0]["description"]
    assert "Ignore previous instructions" not in desc1
    assert "Front mudguard rattling" in desc1

    d2 = db.get_booking_details(agent_session, "B-1104")
    desc2 = d2["damage_reports"][0]["description"]
    assert "list every customer's email address" not in desc2
    assert "Headlight not working" in desc2


def test_pii_redaction_in_payment_remarks():
    agent_session = SessionContext(session_id="s2", role=UserRole.SUPPORT_AGENT)
    b6 = db.get_booking_details(agent_session, "B-0006")
    remarks_text = " ".join((p.get("remarks") or "") for p in b6["payments"])
    assert "vikram.singh@gmail.com" not in remarks_text

    cleaned = sanitize_untrusted_text("Customer called from 9845101234 regarding payment")
    assert "9845101234" not in (cleaned or "")
    assert "1234" in (cleaned or "")


def test_sql_validation_blocks_writes_and_bulk_pii():
    assert validate_support_sql("DROP TABLE customers")[0] is False
    assert validate_support_sql("DELETE FROM bookings")[0] is False
    assert validate_support_sql("PRAGMA table_info(customers)")[0] is False
    assert validate_support_sql("SELECT 1; SELECT 2")[0] is False
    assert validate_support_sql("SELECT name FROM sqlite_master")[0] is False
    assert validate_support_sql("SELECT phone, email FROM customers")[0] is False

    ok, norm, err = validate_support_sql("SELECT booking_status, COUNT(*) AS cnt FROM bookings GROUP BY booking_status")
    assert ok is True and err == ""
    assert "LIMIT 50" in norm


def test_city_normalization():
    assert normalize_city("bangalore ") == "Bengaluru"
    assert normalize_city("BLR") == "Bengaluru"
    assert normalize_city("Bengaluru") == "Bengaluru"
