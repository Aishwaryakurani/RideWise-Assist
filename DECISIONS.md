# RideWise Assist — Engineering Decisions & Trade-offs

## 1. What were your three most important design decisions, and why?

### Decision 1: Deterministic Policy Calculator (`calculator.py`) instead of Pure LLM Math
When inspecting `ridewise.db` alongside the five policy PDFs, we found subtle edge cases where general-purpose LLMs routinely make arithmetic or boundary errors:
- **UTC vs. IST policy cutoffs**: Database timestamps are UTC, while Policy v2 (`RW-POL-03`) starts at `2026-07-01 00:00:00 IST` (`2026-06-30 18:30:00 UTC`). Bookings like `B-1165` (`booked_at = 2026-06-30 20:15:00 UTC`) fall in June in UTC but July 1 in IST—switching the refund slab from 50% (v1) to 75% (v2).
- **Tier grace cliffs**: `GOLD` customers get a 30-minute late grace period (`B-0001` at 20 min late = ₹0), but exceeding 30 minutes (`B-0166` at 31 min late) triggers full lateness from minute 1 rounded up to whole hours at `1.5× hourly_rate`.
- **Multi-instalment & failed payments + GST**: `BOOKING` payments may span 2–3 instalments alongside `FAILED` retries (never charged), while security deposits carry 0% GST and rental/penalty fees carry 18% GST.

Offloading all arithmetic and booking audits to deterministic Python guarantees zero calculation drift, repeatable unit tests, and fewer LLM round-trips (preserving rate-limited quota).

### Decision 2: Asymmetric Role-Scoped Tooling & Defense-in-Depth (`security.py`, `db.py`)
Rather than relying solely on system-prompt instructions to separate Customer and Support Agent entitlements, we enforced isolation structurally:
- **Customer sessions** have **no SQL tool**. They only receive server-bound parameterized tools where `customer_id` is pinned from `SessionContext` (ignoring any ID supplied by the user or model).
- **Support Agent sessions** get `run_read_only_sql`, protected by a SQL validator (`SELECT`/`WITH` only, single statement, no `PRAGMA`/`ATTACH`/write verbs, `LIMIT 50` cap, bulk PII export blocking), SQLite `mode=ro` + `PRAGMA query_only = ON`, and automatic PII masking.
- **Indirect prompt injection & PII leak defense**: Inspecting `ridewise.db` revealed adversarial instructions inside `damage_reports.description` (`DMG0003`, `DMG0009`) and leaked phone numbers/emails in `payments.remarks`. We sanitize untrusted text fields and mask embedded PII before data reaches the LLM.

### Decision 3: Dynamic PDF Indexing + Scanned-Annexure Supplements + Pure-Python BM25 (`policies.py`)
Reading the PDFs visually revealed that `03_Cancellation_and_Refund_Policy_v2.pdf` (Annexure 1) and `04_Late_Return_and_Damage_Penalty_Schedule.pdf` (Annexure A) embed critical policy tables as scanned raster images, and `05_EV_User_Guide_and_FAQ.pdf` uses diagrams (`Figure 1`, `Figure 2`) that plain text extraction (`pypdf`) cannot read. Combining dynamic `pypdf` indexing (so newly added PDFs are automatically indexed on `/api/policies/reload`) with verified visual transcriptions and a zero-dependency BM25 retriever achieves fast (<1 minute) setup while capturing 100% of policy rules.

---

## 2. Which alternatives did you consider and reject?
- **Single Text-to-SQL pipeline for both roles**: Rejected because asking an LLM to always append `WHERE customer_id = ...` in Customer mode is brittle under multi-table joins and indirect prompt injections.
- **Heavy embedding/vector-DB stack (`sentence-transformers`, `ChromaDB`, `LangChain`)**: Rejected because installing multi-hundred-MB ML wheels slows local setup and is unnecessary overhead for five structured policy documents (~12 pages total). Pure-Python BM25 + section chunking is transparent, deterministic, and instant.
- **Hardcoding policy prose in prompts**: Rejected because it fails adaptability when policy documents are updated or extended.
- **Streamlit UI**: Rejected in favor of Flask + zero-CDN HTML/JS, which avoids Streamlit's full-script rerun quirks when managing explicit session switching, custom source/SQL verification drawers, and clean HTTP 503 retry states under LLM rate limits.

---

## 3. Where does your assistant currently fail or behave poorly?
1. **Un-supplemented scanned PDFs**: If an administrator drops a brand-new PDF into `data/policies/` that is *purely* a scanned image with no embedded text layer, `pypdf` will extract empty text until an OCR/vision step is added.
2. **Complex multi-hop operational queries**: Asking Support Agent mode for fleet-wide discrepancy audits across all 1,800 bookings (e.g., recomputing expected vs. actual penalties in SQL alone) can strain SQLite query complexity or hit the 50-row safety cap if the model writes non-aggregated queries.
3. **Ephemeral session storage**: Conversation history is stored in memory (`self.sessions`), so restarting the server clears active chats.
4. **Lexical BM25 limits**: Queries phrased completely differently from policy wording (without overlapping keywords) can rank lower than semantic embeddings would.

---

## 4. What would you build next with one more week?
1. **Automated Vision/OCR PDF Ingestion**: Run newly added image-only PDF pages through Tesseract or the LLM vision endpoint at index time so scanned policies work out-of-the-box without manual supplements.
2. **Database-Wide Policy Audit Views & Reconciliation Job**: Expose an indexed read-only analytics helper (`audit_discrepancies`) for Support Agents to answer management questions across all 1,800 bookings without complex SQL.
3. **Persistent Session Store & Auth**: Persist conversations in a separate app-state SQLite file (leaving `ridewise.db` untouched) and integrate real OAuth/JWT customer login.
4. **Automated Evaluation Suite & Streaming**: Add SSE token streaming in the UI and a golden Q&A benchmark harness tracking correctness, citation recall, and adversarial injection pass rate on every commit.
