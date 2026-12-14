"""Unit tests for RideWise deterministic policy calculations and DB audits."""

from ridewise_assist import calculator, db
from ridewise_assist.security import SessionContext, UserRole


def test_rental_charge_worked_examples():
    # RW-POL-01 section 4.2: hourly=80, daily=700
    assert calculator.calculate_rental_charge(4, 80, 700, "EV_SCOOTER")["base_rental_charge"] == 320.0
    assert calculator.calculate_rental_charge(10, 80, 700, "EV_SCOOTER")["base_rental_charge"] == 700.0
    assert calculator.calculate_rental_charge(24, 80, 700, "EV_SCOOTER")["base_rental_charge"] == 700.0
    assert calculator.calculate_rental_charge(27, 80, 700, "EV_SCOOTER")["base_rental_charge"] == 940.0

    # Security deposit rules
    assert calculator.calculate_rental_charge(4, 120, 1200, "BIKE")["security_deposit_no_gst"] == 1000.0
    assert calculator.calculate_rental_charge(4, 60, 550, "SCOOTER")["security_deposit_no_gst"] == 0.0
    assert calculator.calculate_rental_charge(24, 60, 550, "SCOOTER")["security_deposit_no_gst"] == 500.0


def test_cancellation_utc_ist_cutoff_boundary():
    # 2026-06-30 18:29:59 UTC == 2026-06-30 23:59:59 IST -> v1
    v1_dt = calculator.parse_utc_timestamp("2026-06-30 18:29:59")
    assert calculator.determine_cancellation_policy_version(v1_dt)["version"] == "v1"

    # 2026-06-30 18:30:00 UTC == 2026-07-01 00:00:00 IST -> v2
    v2_dt = calculator.parse_utc_timestamp("2026-06-30 18:30:00")
    assert calculator.determine_cancellation_policy_version(v2_dt)["version"] == "v2"


def test_real_db_booking_b1165_uses_v2_policy():
    session = SessionContext(session_id="test", role=UserRole.SUPPORT_AGENT)
    detail = db.get_booking_details(session, "B-1165")
    audit = detail["policy_audit"]
    # Booked 2026-06-30 20:15:00 UTC == 2026-07-01 01:45:00 IST -> v2 (20h before -> 75%)
    assert audit["cancellation_calculation"]["policy_version"] == "v2"
    assert audit["cancellation_calculation"]["refund_percentage"] == 75
    assert audit["cancellation_calculation"]["refund_base_amount"] == 240.0
    assert audit["cancellation_calculation"]["refund_gst_amount"] == 43.2


def test_gold_grace_period_boundary_on_real_bookings():
    session = SessionContext(session_id="test", role=UserRole.SUPPORT_AGENT)
    # B-0001: CUST0001 (GOLD), 20 min late -> 0 fee
    b1 = db.get_booking_details(session, "B-0001")["policy_audit"]["late_return_calculation"]
    assert b1["grace_applied"] is True
    assert b1["late_fee_base"] == 0.0

    # B-0166: GOLD, 31 min late -> grace exceeded, 1 hr charged
    b166 = db.get_booking_details(session, "B-0166")["policy_audit"]["late_return_calculation"]
    assert b166["grace_applied"] is False
    assert b166["hours_billed"] == 1
    assert b166["late_fee_base"] == 135.0


def test_ev_battery_threshold():
    below = calculator.calculate_ev_battery_fee("EV_SCOOTER", 9)
    assert below["applies"] is True
    assert below["fee_base"] == 150.0
    assert below["fee_gst"] == 27.0

    exact_ten = calculator.calculate_ev_battery_fee("EV_SCOOTER", 10)
    assert exact_ten["applies"] is False
    assert exact_ten["fee_base"] == 0.0
