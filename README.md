# RideWise Assist

Conversational AI assistant for **RideWise Mobility** (Bengaluru two-wheeler & EV rentals) serving **Customers** and **Support Agents** using RideWise's operational SQLite database and policy documents.

---

## Architecture Overview

```mermaid
flowchart TD
    UI["Web Chat UI (templates/index.html)<br/>Role Selector · Customer ID · New Chat · Verification Drawer"]
    API["Flask REST API (ridewise_assist/web.py)<br/>/api/session · /api/chat · /api/health · /api/policies/reload"]
    ORCH["Assistant Orchestrator (ridewise_assist/assistant.py)<br/>Role-Scoped Tools · Conversation Memory · Audit Trace"]
    LLM["Resilient LLM Client (ridewise_assist/llm_client.py)<br/>NeoStats OpenAI-Compatible API · Retries & 429 Backoff"]
    SEC["Security & Guardrails (ridewise_assist/security.py)<br/>RBAC · PII Masking · Injection Sanitizer · SQL Validator"]
    DB["Read-Only SQLite Layer (ridewise_assist/db.py)<br/>data/ridewise.db (mode=ro, PRAGMA query_only=ON)"]
    CALC["Deterministic Policy Calculator (ridewise_assist/calculator.py)<br/>Rental + 18% GST · v1/v2 IST Cutoff · GOLD Grace · EV <10%"]
    POL["Dynamic Policy Indexer (ridewise_assist/policies.py)<br/>pypdf + Scanned Annexure Supplements + Pure-Python BM25"]

    UI <--> API
    API <--> ORCH
    ORCH <--> LLM
    ORCH --> SEC
    ORCH --> DB
    ORCH --> CALC
    ORCH --> POL
    DB --> CALC
```

### Key Engineering Highlights
- **Strict Role-Based Access Control (RBAC)**:
  - **Customer Mode**: Locked to the session's verified `customer_id`. Arbitrary SQL execution is completely disabled; the assistant can only call server-bound tools (`get_my_account`, `get_booking_details` with ownership check, `get_available_fleet_rates`, `search_policies`, `calculate_policy_quote`).
  - **Support Agent Mode**: Accesses operational analytics via AST/token-validated read-only SQL (`SELECT`/`WITH` only, `LIMIT 50`, `mode=ro`, `PRAGMA query_only=ON`), with automatic PII masking (`phone`, `email`, `driving_license_no`, `date_of_birth`) and bulk PII export blocking.
- **Prompt Injection & PII Leak Defense**: Untrusted free-text DB columns (`damage_reports.description`, `payments.remarks`) are sanitized before reaching the LLM, neutralizing embedded prompt injections and redacting leaked phone numbers/emails.
- **Deterministic Policy Math & UTC→IST Accuracy**: Calculations for rental charges, 18% GST vs 0% GST security deposits, Policy v1 vs v2 (`2026-07-01 00:00:00 IST` = `2026-06-30 18:30:00 UTC` on `booked_at`), GOLD 30-minute late grace periods, and EV `<10%` battery fees run in deterministic Python code.
- **Scanned Annexure Coverage**: Dynamically indexes `data/policies/*.pdf` via `pypdf` and merges verified visual transcriptions for the scanned annexures (`RW-POL-03` Annexure 1, `RW-POL-04` Annexure A, and `RW-POL-05` Figures 1–2).
- **Verifiable Answers**: Every reply includes a collapsible **Verify Sources & Calculations** panel displaying exact policy citations, executed SQL queries, and deterministic math breakdowns.

---

## Setup & Run Instructions (< 5 Minutes)

### Prerequisites
- Python **3.10+**
- NeoStats-hosted LLM credentials (`OPENAI_API_KEY`, `OPENAI_MODEL`, and optional `OPENAI_BASE_URL`)

### 1. Create and activate a virtual environment
```bash
python -m venv .venv
```
- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure NeoStats LLM credentials
Copy `.env.example` to `.env` and populate the credentials provided by NeoStats (never commit `.env`):
```bash
cp .env.example .env
```
Environment variables in `.env`:
| Variable | Required | Default | Description |
|---|---|---|---|
| `OPENAI_API_KEY` | Yes | — | NeoStats-provided API key |
| `OPENAI_MODEL` | No | `gpt-6-luna` | NeoStats-hosted model name |
| `OPENAI_BASE_URL` | No | *(empty)* | Custom OpenAI-compatible base URL if provided |
| `FLASK_HOST` | No | `127.0.0.1` | Host interface to bind |
| `FLASK_PORT` | No | `5000` | Port to serve the web UI |
| `LLM_TIMEOUT_SECONDS` | No | `45` | Request timeout per LLM call |
| `LLM_MAX_RETRIES` | No | `2` | Exponential-backoff retries on 429/timeout |

### 4. Start the application
```bash
python run.py
```
Open **http://127.0.0.1:5000** in your browser.

- Select **Customer** (e.g., `CUST0001`, `CUST0150`, `CUST0141`) or **Support Agent** and click **Start / Switch Session**.
- Click **New Conversation** at any time to clear conversation history and start fresh.

---

## Running Tests
All unit and integration tests (offline, using a deterministic mock LLM client for API tests) can be run via:
```bash
pytest -v tests
```

---

## Project Structure
```text
ridewise-ai/
├── .env.example               # Template for NeoStats LLM credentials (no secrets)
├── .gitignore
├── DECISIONS.md               # Design decisions, trade-offs, limitations & roadmap
├── README.md
├── requirements.txt
├── run.py                     # Flask app entry point
├── data/                      # Unmodified provided database, dictionary & 5 policy PDFs
│   ├── data_dictionary.md
│   ├── ridewise.db
│   └── policies/
├── ridewise_assist/
│   ├── assistant.py           # Tool-calling orchestrator, role prompts & trace builder
│   ├── calculator.py          # Deterministic policy math & UTC->IST booking auditor
│   ├── config.py              # Env configuration, IST constants & city normalization
│   ├── db.py                  # Read-only SQLite wrapper & dynamic schema introspection
│   ├── llm_client.py          # Resilient OpenAI-compatible client with 429 backoff
│   ├── policies.py            # Dynamic PDF loader + visual annexures + BM25 search
│   ├── security.py            # RBAC, PII masking, injection sanitizer & SQL validator
│   └── web.py                 # Flask REST endpoints (/api/session, /api/chat, /api/health)
├── templates/
│   └── index.html             # Single-page chat UI with verification drawer
└── tests/
    ├── test_assistant.py
    ├── test_calculator.py
    ├── test_policies.py
    └── test_security.py
```
