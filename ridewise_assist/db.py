"""Read-only SQLite data access layer with role-based isolation and schema introspection."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ridewise_assist.calculator import audit_booking
from ridewise_assist.config import DATA_DICT_PATH, DB_PATH, RIDEWISE_HUBS, normalize_city
from ridewise_assist.security import (
    SessionContext,
    UserRole,
    sanitize_row,
    validate_support_sql,
)


def open_readonly_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Open a strictly read-only SQLite connection."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    return conn


def get_schema_summary(db_path: Path = DB_PATH, dict_path: Path = DATA_DICT_PATH) -> str:
    """Dynamically introspect SQLite schema and attach domain/city normalization hints."""
    conn = open_readonly_connection(db_path)
    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        lines = ["RideWise SQLite Schema (all timestamps UTC 'YYYY-MM-DD HH:MM:SS', money in INR ₹):"]
        for table in tables:
            cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
            col_desc = ", ".join(f"{c['name']} ({c['type']})" for c in cols)
            lines.append(f"- {table}: {col_desc}")
        lines.append(
            "Notes: customers.city contains unnormalized variants such as 'Bengaluru', 'Bangalore', "
            "'BLR', 'bangalore '; normalize with LOWER(TRIM(city)) IN ('bengaluru','bangalore','blr'). "
            "Booking status codes: UPC, ONG, CMP, CNL_U, CNL_S, NSH. "
            "Policy v2 cutoff is '2026-06-30 18:30:00' UTC (2026-07-01 00:00:00 IST)."
        )
        if dict_path.exists():
            lines.append(f"Data dictionary file present: {dict_path.name}")
        return "\n".join(lines)
    finally:
        conn.close()


def customer_exists(customer_id: str, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    """Verify whether a customer_id exists and return minimal safe display metadata."""
    conn = open_readonly_connection(db_path)
    try:
        row = conn.execute(
            "SELECT customer_id, full_name, city, kyc_status, customer_tier FROM customers WHERE UPPER(customer_id) = UPPER(?)",
            (customer_id.strip(),),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["city"] = normalize_city(data.get("city"))
        return data
    finally:
        conn.close()


def get_customer_overview(
    session: SessionContext,
    target_customer_id: str | None = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Fetch a customer's profile and booking summary, strictly honoring session role."""
    if session.role == UserRole.CUSTOMER:
        if not session.customer_id:
            return {"error": "Customer session requires a valid customer_id."}
        if target_customer_id and target_customer_id.strip().upper() != session.customer_id.upper():
            return {
                "error": "ACCESS_DENIED: Customers may only view their own account and bookings."
            }
        effective_id = session.customer_id
        mask_pii = False
    else:
        if not target_customer_id:
            return {"error": "Please provide a customer_id to look up."}
        effective_id = target_customer_id.strip().upper()
        mask_pii = True

    conn = open_readonly_connection(db_path)
    try:
        cust_row = conn.execute(
            "SELECT * FROM customers WHERE UPPER(customer_id) = UPPER(?)",
            (effective_id,),
        ).fetchone()
        if not cust_row:
            return {"error": f"Customer '{effective_id}' was not found."}

        customer = sanitize_row(dict(cust_row), mask_pii=mask_pii)
        if session.role == UserRole.CUSTOMER:
            # Even for the customer themselves, avoid echoing sensitive licence/DOB verbatim unless needed
            customer = sanitize_row(dict(cust_row), mask_pii=True)
            customer["full_name"] = cust_row["full_name"]
        customer["city_normalized"] = normalize_city(customer.get("city"))

        bookings = [
            dict(r)
            for r in conn.execute(
                """
                SELECT b.*, v.model, v.vehicle_type, v.hub_name, v.registration_no
                FROM bookings b
                JOIN vehicles v ON b.vehicle_id = v.vehicle_id
                WHERE UPPER(b.customer_id) = UPPER(?)
                ORDER BY b.booked_at DESC
                """,
                (effective_id,),
            ).fetchall()
        ]
        return {
            "customer": customer,
            "total_bookings": len(bookings),
            "bookings": bookings[:25],
        }
    finally:
        conn.close()


def get_booking_details(
    session: SessionContext,
    booking_id: str,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Fetch full booking, vehicle, sanitized payments, damage reports, and deterministic audit."""
    bid = booking_id.strip().upper()
    conn = open_readonly_connection(db_path)
    try:
        b_row = conn.execute(
            "SELECT * FROM bookings WHERE UPPER(booking_id) = UPPER(?)",
            (bid,),
        ).fetchone()
        if not b_row:
            return {"error": f"Booking '{bid}' was not found."}
        booking = dict(b_row)

        if session.role == UserRole.CUSTOMER:
            if not session.customer_id or booking["customer_id"].upper() != session.customer_id.upper():
                return {
                    "error": (
                        f"ACCESS_DENIED: Booking '{bid}' does not belong to customer "
                        f"{session.customer_id}."
                    )
                }

        c_row = conn.execute(
            "SELECT * FROM customers WHERE customer_id = ?",
            (booking["customer_id"],),
        ).fetchone()
        v_row = conn.execute(
            "SELECT * FROM vehicles WHERE vehicle_id = ?",
            (booking["vehicle_id"],),
        ).fetchone()
        p_rows = conn.execute(
            "SELECT * FROM payments WHERE booking_id = ? ORDER BY paid_at ASC",
            (booking["booking_id"],),
        ).fetchall()
        d_rows = conn.execute(
            "SELECT * FROM damage_reports WHERE booking_id = ? ORDER BY reported_at ASC",
            (booking["booking_id"],),
        ).fetchall()

        customer = sanitize_row(dict(c_row), mask_pii=True)
        customer["city_normalized"] = normalize_city(customer.get("city"))
        vehicle = dict(v_row)
        payments = [sanitize_row(dict(r), mask_pii=True) for r in p_rows]
        damages = [sanitize_row(dict(r), mask_pii=True) for r in d_rows]

        audit = audit_booking(
            booking=booking,
            customer=dict(c_row),
            vehicle=vehicle,
            payments=[dict(r) for r in p_rows],
            damage_reports=[dict(r) for r in d_rows],
        )

        return {
            "booking": booking,
            "customer": customer,
            "vehicle": vehicle,
            "payments": payments,
            "damage_reports": damages,
            "policy_audit": audit,
        }
    finally:
        conn.close()


def get_available_fleet_rates(
    hub_name: str | None = None,
    vehicle_type: str | None = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Return published vehicle models, rates, and active hub availability (safe for both roles)."""
    conn = open_readonly_connection(db_path)
    try:
        clauses = ["status = 'ACTIVE'"]
        params: list[Any] = []
        if hub_name:
            clauses.append("LOWER(hub_name) = LOWER(?)")
            params.append(hub_name.strip())
        if vehicle_type:
            clauses.append("UPPER(vehicle_type) = UPPER(?)")
            params.append(vehicle_type.strip())

        where_sql = " AND ".join(clauses)
        rows = conn.execute(
            f"""
            SELECT model, vehicle_type, hub_name, hourly_rate, daily_rate,
                   battery_capacity_kwh, COUNT(*) AS active_units
            FROM vehicles
            WHERE {where_sql}
            GROUP BY model, vehicle_type, hub_name, hourly_rate, daily_rate, battery_capacity_kwh
            ORDER BY hub_name, vehicle_type, hourly_rate
            """,
            params,
        ).fetchall()
        return {
            "hubs": list(RIDEWISE_HUBS),
            "fleet_summary": [dict(r) for r in rows],
        }
    finally:
        conn.close()


def execute_support_sql(
    session: SessionContext,
    sql: str,
    purpose: str = "",
    max_rows: int = 50,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Execute a validated read-only SQL query exclusively for Support Agent sessions."""
    if session.role != UserRole.SUPPORT_AGENT:
        return {
            "error": "ACCESS_DENIED: Arbitrary operational SQL queries are restricted to Support Agents."
        }

    is_valid, normalized_sql, err = validate_support_sql(sql, max_rows=max_rows)
    if not is_valid:
        return {"error": f"SQL_BLOCKED: {err}"}

    conn = open_readonly_connection(db_path)
    try:
        rows = conn.execute(normalized_sql).fetchall()
        sanitized_rows = [sanitize_row(dict(r), mask_pii=True) for r in rows]
        return {
            "purpose": purpose,
            "executed_sql": normalized_sql,
            "row_count": len(sanitized_rows),
            "rows": sanitized_rows,
        }
    except sqlite3.Error as exc:
        return {"error": f"SQL_ERROR: {exc}", "attempted_sql": normalized_sql}
    finally:
        conn.close()
