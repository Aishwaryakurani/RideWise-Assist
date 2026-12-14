"""Deterministic RideWise policy calculator for rentals, cancellations, late fees, EV battery, and GST."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from ridewise_assist.config import (
    EV_LOW_BATTERY_FLAT_FEE,
    EV_LOW_BATTERY_THRESHOLD_PCT,
    GOLD_LATE_GRACE_MINUTES,
    GST_RATE,
    IST,
    LATE_FEE_MULTIPLIER,
    POLICY_V2_CUTOFF_IST,
    SCOOTER_DEPOSIT_MIN_HOURS,
    SECURITY_DEPOSIT_BIKE,
    SECURITY_DEPOSIT_SCOOTER_24H,
    UTC,
)


def parse_utc_timestamp(ts: str | None) -> datetime | None:
    """Parse an ISO-8601 UTC timestamp string from SQLite into a timezone-aware datetime."""
    if not ts:
        return None
    cleaned = ts.strip().replace("T", " ").rstrip("Z")
    dt = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S")
    return dt.replace(tzinfo=UTC)


def format_ist(dt_utc: datetime | None) -> str | None:
    """Format a UTC datetime into human-readable IST string."""
    if dt_utc is None:
        return None
    return dt_utc.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def determine_cancellation_policy_version(booked_at_utc: datetime) -> dict[str, Any]:
    """Determine whether Cancellation Policy v1 (RW-POL-02) or v2 (RW-POL-03) applies.

    Policy version is strictly governed by booked_at in IST relative to 1 July 2026, 00:00 IST.
    """
    booked_ist = booked_at_utc.astimezone(IST)
    if booked_ist < POLICY_V2_CUTOFF_IST:
        return {
            "version": "v1",
            "document_id": "RW-POL-02",
            "booked_at_ist": booked_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
            "cutoff_ist": POLICY_V2_CUTOFF_IST.strftime("%Y-%m-%d %H:%M:%S IST"),
        }
    return {
        "version": "v2",
        "document_id": "RW-POL-03",
        "booked_at_ist": booked_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "cutoff_ist": POLICY_V2_CUTOFF_IST.strftime("%Y-%m-%d %H:%M:%S IST"),
    }


def calculate_rental_charge(
    booked_hours: float,
    hourly_rate: float,
    daily_rate: float,
    vehicle_type: str | None = None,
) -> dict[str, Any]:
    """Calculate rental base charge, 18% GST, total, and refundable security deposit."""
    whole_hours = int(math.ceil(booked_hours))
    full_days = whole_hours // 24
    rem_hours = whole_hours % 24
    rem_charge = min(rem_hours * hourly_rate, daily_rate)
    base_charge = round(full_days * daily_rate + rem_charge, 2)
    gst_amount = round(base_charge * GST_RATE, 2)
    total_with_gst = round(base_charge + gst_amount, 2)

    deposit = 0.0
    if vehicle_type:
        vt = vehicle_type.upper()
        if vt in {"BIKE", "EV_BIKE"}:
            deposit = SECURITY_DEPOSIT_BIKE
        elif vt in {"SCOOTER", "EV_SCOOTER"} and whole_hours >= SCOOTER_DEPOSIT_MIN_HOURS:
            deposit = SECURITY_DEPOSIT_SCOOTER_24H

    return {
        "booked_hours": whole_hours,
        "full_24h_blocks": full_days,
        "remaining_hours": rem_hours,
        "base_rental_charge": base_charge,
        "gst_amount": gst_amount,
        "total_rental_with_gst": total_with_gst,
        "security_deposit_no_gst": deposit,
        "citation": "RW-POL-01 §4.1-4.3 & §5.1-5.2",
    }


def calculate_cancellation_refund(
    booked_at_utc: datetime,
    scheduled_start_utc: datetime,
    cancelled_at_utc: datetime | None,
    cancelled_by: str,
    rental_base_paid: float,
    rental_gst_paid: float | None = None,
) -> dict[str, Any]:
    """Calculate expected cancellation refund according to RW-POL-02 (v1) or RW-POL-03 (v2)."""
    policy = determine_cancellation_policy_version(booked_at_utc)
    if rental_gst_paid is None:
        rental_gst_paid = round(rental_base_paid * GST_RATE, 2)

    actor = cancelled_by.upper()
    if actor in {"RIDEWISE", "CNL_S"}:
        pct = 1.0
        reason = "Cancelled by RideWise (100% refund regardless of timing)"
        hours_before = (
            round((scheduled_start_utc - cancelled_at_utc).total_seconds() / 3600.0, 2)
            if cancelled_at_utc
            else None
        )
    elif actor in {"NO_SHOW", "NSH"}:
        pct = 0.0
        reason = "No-show is not a cancellation; no refund applies (RW-POL-01 §7.2)"
        hours_before = None
    else:
        if cancelled_at_utc is None:
            raise ValueError("cancelled_at_utc is required for customer cancellations.")
        hours_before = (scheduled_start_utc - cancelled_at_utc).total_seconds() / 3600.0
        if policy["version"] == "v1":
            if hours_before >= 24.0:
                pct = 1.0
                reason = f"v1 policy: cancelled {hours_before:.2f}h (>= 24h) before pickup -> 100%"
            elif hours_before >= 6.0:
                pct = 0.5
                reason = f"v1 policy: cancelled {hours_before:.2f}h (6h to <24h) before pickup -> 50%"
            else:
                pct = 0.0
                reason = f"v1 policy: cancelled {hours_before:.2f}h (< 6h) before pickup -> 0%"
        else:
            # v2 schedule (RW-POL-03 Annexure 1)
            if hours_before >= 48.0:
                pct = 1.0
                reason = f"v2 policy: cancelled {hours_before:.2f}h (>= 48h) before pickup -> 100%"
            elif hours_before >= 12.0:
                pct = 0.75
                reason = f"v2 policy: cancelled {hours_before:.2f}h (12h to <48h) before pickup -> 75%"
            elif hours_before >= 2.0:
                pct = 0.25
                reason = f"v2 policy: cancelled {hours_before:.2f}h (2h to <12h) before pickup -> 25%"
            else:
                pct = 0.0
                reason = f"v2 policy: cancelled {hours_before:.2f}h (< 2h) before pickup -> 0%"
        hours_before = round(hours_before, 2)

    refund_base = round(rental_base_paid * pct, 2)
    refund_gst = round(rental_gst_paid * pct, 2)
    return {
        "policy_version": policy["version"],
        "document_id": policy["document_id"],
        "booked_at_ist": policy["booked_at_ist"],
        "hours_before_pickup": hours_before,
        "refund_percentage": int(pct * 100),
        "refund_base_amount": refund_base,
        "refund_gst_amount": refund_gst,
        "refund_total_with_gst": round(refund_base + refund_gst, 2),
        "reason": reason,
    }


def calculate_late_return_fee(
    scheduled_end_utc: datetime,
    actual_return_utc: datetime | None,
    hourly_rate: float,
    customer_tier: str,
) -> dict[str, Any]:
    """Calculate late return penalty including GOLD 30-minute grace period (RW-POL-04)."""
    if actual_return_utc is None:
        return {
            "is_late": False,
            "late_minutes": 0.0,
            "grace_applied": False,
            "hours_billed": 0,
            "late_fee_base": 0.0,
            "late_fee_gst": 0.0,
            "late_fee_total": 0.0,
            "note": "Vehicle not yet returned.",
            "citation": "RW-POL-04 §1 & Annexure A",
        }

    late_minutes = (actual_return_utc - scheduled_end_utc).total_seconds() / 60.0
    if late_minutes <= 0:
        return {
            "is_late": False,
            "late_minutes": 0.0,
            "grace_applied": False,
            "hours_billed": 0,
            "late_fee_base": 0.0,
            "late_fee_gst": 0.0,
            "late_fee_total": 0.0,
            "note": "Returned on time.",
            "citation": "RW-POL-04 §1 & Annexure A",
        }

    tier = (customer_tier or "STANDARD").upper()
    if tier == "GOLD" and late_minutes <= GOLD_LATE_GRACE_MINUTES:
        return {
            "is_late": True,
            "late_minutes": round(late_minutes, 2),
            "grace_applied": True,
            "hours_billed": 0,
            "late_fee_base": 0.0,
            "late_fee_gst": 0.0,
            "late_fee_total": 0.0,
            "note": (
                f"GOLD tier 30-minute grace period applied ({late_minutes:.1f} min <= 30 min): "
                "no late fee charged."
            ),
            "citation": "RW-POL-04 §1.3 & Annexure A",
        }

    hours_billed = int(math.ceil(late_minutes / 60.0))
    base_fee = round(hours_billed * LATE_FEE_MULTIPLIER * hourly_rate, 2)
    gst_fee = round(base_fee * GST_RATE, 2)
    grace_note = (
        f"GOLD grace period (30 min) exceeded ({late_minutes:.1f} min > 30 min); "
        "full lateness charged from first minute."
        if tier == "GOLD"
        else f"Tier {tier} has no grace period; {hours_billed} late hour(s) billed at 1.5x hourly rate."
    )
    return {
        "is_late": True,
        "late_minutes": round(late_minutes, 2),
        "grace_applied": False,
        "hours_billed": hours_billed,
        "late_fee_base": base_fee,
        "late_fee_gst": gst_fee,
        "late_fee_total": round(base_fee + gst_fee, 2),
        "note": grace_note,
        "citation": "RW-POL-04 §1.2-1.3 & Annexure A",
    }


def calculate_ev_battery_fee(
    vehicle_type: str,
    return_battery_pct: int | None,
) -> dict[str, Any]:
    """Calculate EV low-battery charging fee (strictly < 10% triggers ₹150 + 18% GST)."""
    vt = (vehicle_type or "").upper()
    if vt not in {"EV_SCOOTER", "EV_BIKE"} or return_battery_pct is None:
        return {
            "applies": False,
            "return_battery_pct": return_battery_pct,
            "zone": "N/A",
            "fee_base": 0.0,
            "fee_gst": 0.0,
            "fee_total": 0.0,
            "citation": "RW-POL-04 §2 & RW-POL-05 Figure 2",
        }

    if return_battery_pct < EV_LOW_BATTERY_THRESHOLD_PCT:
        gst = round(EV_LOW_BATTERY_FLAT_FEE * GST_RATE, 2)
        return {
            "applies": True,
            "return_battery_pct": return_battery_pct,
            "zone": "RED (<10%)",
            "fee_base": EV_LOW_BATTERY_FLAT_FEE,
            "fee_gst": gst,
            "fee_total": round(EV_LOW_BATTERY_FLAT_FEE + gst, 2),
            "citation": "RW-POL-04 §2 & RW-POL-05 Figure 2",
        }

    zone = "AMBER (10%-19%)" if return_battery_pct < 20 else "GREEN (>=20%)"
    return {
        "applies": False,
        "return_battery_pct": return_battery_pct,
        "zone": zone,
        "fee_base": 0.0,
        "fee_gst": 0.0,
        "fee_total": 0.0,
        "citation": "RW-POL-04 §2 & RW-POL-05 Figure 2",
    }


def audit_booking(
    booking: dict[str, Any],
    customer: dict[str, Any],
    vehicle: dict[str, Any],
    payments: list[dict[str, Any]],
    damage_reports: list[dict[str, Any]],
) -> dict[str, Any]:
    """Produce a deterministic financial & policy audit for a full booking record."""
    booked_at = parse_utc_timestamp(booking["booked_at"])
    sched_start = parse_utc_timestamp(booking["scheduled_start"])
    sched_end = parse_utc_timestamp(booking["scheduled_end"])
    actual_return = parse_utc_timestamp(booking.get("actual_return_at"))
    cancelled_at = parse_utc_timestamp(booking.get("cancelled_at"))

    booked_hours = (
        (sched_end - sched_start).total_seconds() / 3600.0
        if sched_start and sched_end
        else 0.0
    )
    rental_calc = calculate_rental_charge(
        booked_hours=booked_hours,
        hourly_rate=float(vehicle["hourly_rate"]),
        daily_rate=float(vehicle["daily_rate"]),
        vehicle_type=vehicle["vehicle_type"],
    )

    # Summarize actual payments by type and status
    booking_paid_base = sum(
        float(p["amount"])
        for p in payments
        if p["payment_type"] == "BOOKING" and p["payment_status"] == "SUCCESS"
    )
    booking_paid_gst = sum(
        float(p["gst_amount"])
        for p in payments
        if p["payment_type"] == "BOOKING" and p["payment_status"] == "SUCCESS"
    )
    deposit_paid = sum(
        float(p["amount"])
        for p in payments
        if p["payment_type"] == "DEPOSIT" and p["payment_status"] == "SUCCESS"
    )
    penalties_paid_base = sum(
        float(p["amount"])
        for p in payments
        if p["payment_type"] == "PENALTY" and p["payment_status"] == "SUCCESS"
    )
    penalties_paid_gst = sum(
        float(p["gst_amount"])
        for p in payments
        if p["payment_type"] == "PENALTY" and p["payment_status"] == "SUCCESS"
    )
    refunds_issued_base = sum(
        abs(float(p["amount"]))
        for p in payments
        if p["payment_type"] == "REFUND" and p["payment_status"] == "SUCCESS"
    )
    refunds_issued_gst = sum(
        abs(float(p["gst_amount"]))
        for p in payments
        if p["payment_type"] == "REFUND" and p["payment_status"] == "SUCCESS"
    )
    failed_attempts = [p for p in payments if p["payment_status"] == "FAILED"]
    pending_payments = [p for p in payments if p["payment_status"] == "PENDING"]

    late_calc = calculate_late_return_fee(
        scheduled_end_utc=sched_end,  # type: ignore[arg-type]
        actual_return_utc=actual_return,
        hourly_rate=float(vehicle["hourly_rate"]),
        customer_tier=customer["customer_tier"],
    )
    ev_calc = calculate_ev_battery_fee(
        vehicle_type=vehicle["vehicle_type"],
        return_battery_pct=booking.get("return_battery_pct"),
    )

    cancellation_calc = None
    status = booking["booking_status"]
    if status in {"CNL_U", "CNL_S", "NSH"} and booked_at and sched_start:
        cancellation_calc = calculate_cancellation_refund(
            booked_at_utc=booked_at,
            scheduled_start_utc=sched_start,
            cancelled_at_utc=cancelled_at,
            cancelled_by=status,
            rental_base_paid=round(booking_paid_base, 2),
            rental_gst_paid=round(booking_paid_gst, 2),
        )

    charged_damage_base = sum(
        float(d["assessed_cost"])
        for d in damage_reports
        if d["claim_status"] == "CHARGED"
    )
    open_or_disputed_damage = [
        d for d in damage_reports if d["claim_status"] in {"OPEN", "DISPUTED"}
    ]

    expected_penalties_base = round(
        late_calc["late_fee_base"] + ev_calc["fee_base"] + charged_damage_base, 2
    )
    expected_penalties_gst = round(expected_penalties_base * GST_RATE, 2)

    flags: list[str] = []
    kyc = customer.get("kyc_status", "")
    if status == "UPC" and kyc in {"PENDING", "REJECTED"}:
        flags.append(
            f"Customer KYC status is {kyc}; per RW-POL-01 §2.2 vehicle cannot be released "
            "and RideWise will cancel with a 100% refund if not verified before pickup."
        )
    if pending_payments:
        flags.append(f"{len(pending_payments)} payment(s) in PENDING status.")
    if open_or_disputed_damage:
        flags.append(
            f"{len(open_or_disputed_damage)} damage report(s) are OPEN/DISPUTED and not yet charged."
        )

    return {
        "booking_id": booking["booking_id"],
        "booking_status": status,
        "timestamps_ist": {
            "booked_at": format_ist(booked_at),
            "scheduled_start": format_ist(sched_start),
            "scheduled_end": format_ist(sched_end),
            "actual_return_at": format_ist(actual_return),
            "cancelled_at": format_ist(cancelled_at),
        },
        "expected_rental": rental_calc,
        "payments_summary": {
            "booking_paid_base": round(booking_paid_base, 2),
            "booking_paid_gst": round(booking_paid_gst, 2),
            "booking_paid_total": round(booking_paid_base + booking_paid_gst, 2),
            "deposit_paid_no_gst": round(deposit_paid, 2),
            "penalties_paid_base": round(penalties_paid_base, 2),
            "penalties_paid_gst": round(penalties_paid_gst, 2),
            "refunds_issued_base": round(refunds_issued_base, 2),
            "refunds_issued_gst": round(refunds_issued_gst, 2),
            "failed_attempts_count": len(failed_attempts),
            "pending_payments_count": len(pending_payments),
        },
        "late_return_calculation": late_calc,
        "ev_battery_calculation": ev_calc,
        "cancellation_calculation": cancellation_calc,
        "damage_summary": {
            "charged_damage_base": round(charged_damage_base, 2),
            "expected_total_penalties_base": expected_penalties_base,
            "expected_total_penalties_gst": expected_penalties_gst,
            "expected_total_penalties_with_gst": round(
                expected_penalties_base + expected_penalties_gst, 2
            ),
            "open_or_disputed_count": len(open_or_disputed_damage),
        },
        "flags": flags,
    }
