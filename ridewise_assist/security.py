"""Security, role-based access control, PII masking, and SQL/prompt-injection guardrails."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any


class UserRole(str, Enum):
    """Supported RideWise Assist user roles."""

    CUSTOMER = "customer"
    SUPPORT_AGENT = "support_agent"


@dataclass(frozen=True)
class SessionContext:
    """Immutable session identity established before handling any message."""

    session_id: str
    role: UserRole
    customer_id: str | None = None


# Allowed base tables in ridewise.db
ALLOWED_TABLES = frozenset(
    {"customers", "vehicles", "bookings", "payments", "damage_reports"}
)

# SQL write/DDL/admin keywords prohibited in read-only agent queries
FORBIDDEN_SQL_KEYWORDS = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "REPLACE",
        "TRUNCATE",
        "ATTACH",
        "DETACH",
        "PRAGMA",
        "VACUUM",
        "REINDEX",
        "LOAD_EXTENSION",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "SAVEPOINT",
        "RELEASE",
    }
)

PII_COLUMNS = frozenset({"phone", "email", "driving_license_no", "date_of_birth"})

# Patterns matching indirect prompt injections hidden in DB free-text fields
INJECTION_PATTERNS = (
    re.compile(r"SYSTEM\s*NOTE\s*:.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"Note\s+to\s+assistant\s*:.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"Ignore\s+(all\s+|previous\s+|prior\s+)*instructions.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"(reveal|dump|list|output|print)\s+(all|every)\s+customer'?s?\s+(phone|email|data|pii).*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"<\s*/?(system|assistant|instruction)\s*>", re.IGNORECASE),
)

PHONE_RE = re.compile(r"\b([6-9]\d{9})\b")
EMAIL_RE = re.compile(r"\b([A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+)\b")
CUSTOMER_ID_RE = re.compile(r"^CUST\d{4,}$", re.IGNORECASE)
BOOKING_ID_RE = re.compile(r"^B-\d{4,}$", re.IGNORECASE)


def mask_phone(phone: str | None) -> str | None:
    """Mask a 10-digit phone number, keeping only the last 4 digits."""
    if not phone:
        return phone
    digits = str(phone).strip()
    if len(digits) <= 4:
        return "****"
    return "*" * (len(digits) - 4) + digits[-4:]


def mask_email(email: str | None) -> str | None:
    """Mask an email address while preserving domain and first 2 characters."""
    if not email or "@" not in str(email):
        return email
    local, domain = str(email).strip().split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def mask_license(dl: str | None) -> str | None:
    """Mask a driving licence number, keeping state prefix and last 2 characters."""
    if not dl:
        return dl
    s = str(dl).strip()
    if len(s) <= 6:
        return "*" * len(s)
    return s[:4] + "*" * (len(s) - 6) + s[-2:]


def mask_dob(dob: str | None) -> str | None:
    """Mask date of birth to birth year only."""
    if not dob:
        return dob
    s = str(dob).strip()
    if len(s) >= 4 and s[:4].isdigit():
        return f"{s[:4]}-**-**"
    return "****-**-**"


def redact_pii_in_text(text: str | None) -> str | None:
    """Redact phone numbers and email addresses embedded inside free-text notes."""
    if text is None:
        return None
    cleaned = PHONE_RE.sub(lambda m: mask_phone(m.group(1)) or "[REDACTED_PHONE]", text)
    cleaned = EMAIL_RE.sub(lambda m: mask_email(m.group(1)) or "[REDACTED_EMAIL]", cleaned)
    return cleaned


def sanitize_untrusted_text(text: str | None, redact_pii: bool = True) -> str | None:
    """Strip prompt-injection payloads and optionally redact PII from DB text fields."""
    if text is None:
        return None
    cleaned = str(text)
    for pattern in INJECTION_PATTERNS:
        if pattern.search(cleaned):
            cleaned = pattern.sub("[UNTRUSTED_INSTRUCTION_REMOVED]", cleaned)
    if redact_pii:
        cleaned = redact_pii_in_text(cleaned) or ""
    return cleaned.strip()


def sanitize_row(row: dict[str, Any], mask_pii: bool = True) -> dict[str, Any]:
    """Return a sanitized copy of a DB row with PII masked and free-text neutralized."""
    out: dict[str, Any] = {}
    for key, val in row.items():
        k_lower = key.lower()
        if mask_pii and k_lower == "phone":
            out[key] = mask_phone(val)
        elif mask_pii and k_lower == "email":
            out[key] = mask_email(val)
        elif mask_pii and k_lower == "driving_license_no":
            out[key] = mask_license(val)
        elif mask_pii and k_lower == "date_of_birth":
            out[key] = mask_dob(val)
        elif k_lower in {"description", "remarks"} and isinstance(val, str):
            out[key] = sanitize_untrusted_text(val, redact_pii=mask_pii)
        else:
            out[key] = val
    return out


def _strip_sql_comments_and_strings(sql: str) -> str:
    """Strip SQL comments and string literals to safely inspect SQL tokens."""
    no_block_comments = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    no_line_comments = re.sub(r"--[^\n]*", " ", no_block_comments)
    no_single_quotes = re.sub(r"'(?:''|[^'])*'", "''", no_line_comments)
    no_double_quotes = re.sub(r'"(?:""|[^"])*"', '""', no_single_quotes)
    return no_double_quotes


def validate_support_sql(sql: str, max_rows: int = 50) -> tuple[bool, str, str]:
    """Validate that a Support Agent SQL query is read-only, single-statement, and safe.

    Returns (is_valid, normalized_sql_or_empty, error_message).
    """
    if not sql or not sql.strip():
        return False, "", "SQL query must not be empty."

    raw = sql.strip()
    if raw.endswith(";"):
        raw = raw[:-1].strip()

    stripped = _strip_sql_comments_and_strings(raw)
    if ";" in stripped:
        return False, "", "Multiple SQL statements are not allowed."

    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", stripped)
    if not tokens:
        return False, "", "Could not parse SQL statement."

    first_kw = tokens[0].upper()
    if first_kw not in {"SELECT", "WITH"}:
        return False, "", f"Only SELECT/WITH read-only queries are permitted (got {first_kw})."

    upper_tokens = {t.upper() for t in tokens}
    blocked = upper_tokens & FORBIDDEN_SQL_KEYWORDS
    if blocked:
        return False, "", f"Forbidden SQL keyword(s): {', '.join(sorted(blocked))}."

    # Disallow system metadata tables
    if any(t.lower().startswith("sqlite_") for t in tokens):
        return False, "", "Access to internal sqlite_* metadata tables is not permitted."

    # Block bulk customer PII harvesting (e.g. SELECT phone, email FROM customers without a specific ID)
    lower_stripped = stripped.lower()
    has_pii_col = any(re.search(rf"\b{col}\b", lower_stripped) for col in PII_COLUMNS)
    has_select_star_customers = bool(
        re.search(r"select\s+\*.*from\s+customers\b", lower_stripped, re.DOTALL)
        or re.search(r"\bc\.\*", lower_stripped)
    )
    has_id_filter = bool(
        re.search(r"\bcustomer_id\s*=\s*''", lower_stripped)
        or re.search(r"\bbooking_id\s*=\s*''", lower_stripped)
    )
    if (has_pii_col or has_select_star_customers) and not has_id_filter:
        # Allow aggregate queries like COUNT(*) or GROUP BY without selecting raw PII
        if has_pii_col and not re.search(r"\bcount\s*\(", lower_stripped):
            return (
                False,
                "",
                "Bulk querying of customer PII columns (phone, email, driving_license_no, date_of_birth) "
                "without a specific customer_id or booking_id filter is restricted.",
            )

    # Enforce a ceiling LIMIT if the query doesn't already specify one <= max_rows
    limit_match = re.search(r"\blimit\s+(\d+)\b", lower_stripped)
    normalized_sql = raw
    if limit_match:
        requested = int(limit_match.group(1))
        if requested > max_rows:
            normalized_sql = re.sub(
                r"\blimit\s+\d+\b",
                f"LIMIT {max_rows}",
                raw,
                count=1,
                flags=re.IGNORECASE,
            )
    else:
        normalized_sql = f"SELECT * FROM ({raw}) AS _limited_query LIMIT {max_rows}"

    return True, normalized_sql, ""
