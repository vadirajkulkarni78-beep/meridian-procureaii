# Meridian ProcureAI — Automated Procurement & Purchase Approval Management System

A complete, offline-capable, AI-assisted web application built for **Meridian Components Pvt. Ltd.** (120 employees, 7 departments) using **Python 3, Flask, SQLite, Bootstrap 5, and Chart.js** — with **zero paid APIs** and **zero mandatory internet dependencies**.

> **Ground Truth:** Seeded directly from `data/ps2_mock_company/ps2_mock_company/` (company hierarchy, employees & leave schedules, vendors, Q4 2026 budgets, Policies P-01 to P-10, 31 inbox email requests, and 2,475 historical process-step records across 300 completed cases).

---

## Key Features

- **Role-Based Access Control (9 Roles)** — Separate views, permissions, and dashboards for Employee, Line Manager, Department Head, Finance Head, Procurement Officer, Procurement Head, IT Manager, Director, and Administrator.
- **Complete Policy Engine (P-01 to P-10)** — Exact approval matrix, quotation checks (including exact ₹50,000 boundary ambiguity flagging), vendor verification & onboarding, Q4 budget validation with committed vs spent tracking, 7-day split purchase detection, working-day SLA reminders & escalations, leave & delegation routing, separation of duties (no self-approval, approver cannot release/pay PO), mandatory named human confirmation, and immutable audit records enforced by SQLite triggers.
- **Offline AI-Assisted Intelligence** — Rule-based request classification, missing-information detection, transparent 0–100 risk score with itemized reasons, and policy-traceable vs advisory recommendations. Never auto-approves or auto-rejects purchases.
- **Procurement Inbox Converter** — Imports and parses all 31 email-style requests from `requests/inbox.json` and `requests/inbox.txt`, flagging missing fields without fabricating data.
- **Live & Historical Analytics** — Strictly separates live application KPIs from the 300 historical cases in `history/past_cases.csv`, exposing queue wait time vs active work time bottlenecks.
- **Vendor Onboarding & Dual Approval** — Mandatory GST Certificate, PAN Card, and Bank Proof upload + Procurement AND Finance Head confirmation.
- **Local Mock Tools Integration** — Integrates with `tools/mock_tools.py` (`http://127.0.0.1:9000`) for simulated email/PO/notify events, with automatic local `tools_log.jsonl` fallback so nothing ever leaves your machine.
- **Security & Data Integrity** — PBKDF2-SHA256 password hashing, CSRF protection, parameterized SQL queries, role authorization decorators, secure file uploads, integer **paise** monetary precision, and SQLite backup/restore.

---

## Quick Start

### 1. Create and activate a virtual environment
```bash
python -m venv venv
# Windows PowerShell:
venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Initialize / Reset Database (optional — auto-seeds on first run)
```bash
python database/seed_data.py --reset
```

### 4. Run the application
```bash
python app.py
```

Open your browser at: **http://127.0.0.1:5000**

*(Optional)* In a second terminal, you may also run the mock external tools server:
```bash
python data/ps2_mock_company/ps2_mock_company/tools/mock_tools.py
```

---

## Demo Login Credentials (All 9 Roles)

Click any card on the login screen to auto-fill credentials!

| Role | Employee | ID | Username | Password |
|---|---|---|---|---|
| **Administrator** | System Administrator | ADMIN01 | `admin` | `Admin@123` |
| **Employee** | Rohan Desai (Engineering) | E01 | `rohan.desai` | `Password@123` |
| **Employee** | Neha Kulkarni (Engineering) | E02 | `neha.kulkarni` | `Password@123` |
| **Line Manager** | Shweta Pawar (Eng Team Lead / E05 Delegate) | E16 | `shweta.pawar` | `Password@123` |
| **Line Manager** | Mr Shetty (Finance Controller) | E10 | `mr.shetty` | `Password@123` |
| **Department Head** | Ms Fernandes (Engineering, on leave Nov 9–20) | E05 | `ms.fernandes` | `Password@123` |
| **Department Head** | Suresh Hegde (Operations) | E06 | `suresh.hegde` | `Password@123` |
| **Finance Head** | Lakshmi Iyer | E11 | `lakshmi.iyer` | `Password@123` |
| **Procurement Officer** | Divya Bhat | E13 | `divya.bhat` | `Password@123` |
| **Procurement Head** | Manjunath Gowda | E14 | `manjunath.gowda` | `Password@123` |
| **IT Manager** | Priya Nair | E08 | `priya.nair` | `Password@123` |
| **Director** | Arjun Mehta (on leave Nov 16–27, no delegate) | E12 | `arjun.mehta` | `Password@123` |

---

## Project Structure

```
Meridian-ProcureAI/
├── app.py                      # Main Flask application, web routes & REST API
├── config.py                   # Offline configuration, world date & defaults
├── requirements.txt            # Python dependencies
├── database/
│   ├── schema.sql              # 17 relational tables, indexes & immutability triggers
│   ├── db.py                   # SQLite connection, backup & restore helpers
│   ├── seed_data.py            # Deterministic seeder from ps2_mock_company
│   └── database.db             # Seeded SQLite database
├── modules/
│   ├── authentication.py       # Hashing, session, CSRF, RBAC decorators
│   ├── utils.py                # Integer paise money math, INR formatting, working days
│   ├── audit.py                # Immutable P-10 audit logging & queries
│   ├── policy_engine.py        # P-01..P-10 engine, AI classifier, risk score (0–100)
│   ├── approval_engine.py      # Workflows, P-06 SLA, P-07 leave, P-08 SoD, PO lifecycle
│   ├── procurement.py          # Request CRUD, inbox.json parser & importer
│   ├── vendor_management.py    # Vendor CRUD, docs & dual onboarding approval
│   ├── budget_management.py    # Dept budgets (allocated/spent/committed) & exceptions
│   ├── notifications.py        # In-app notifications + local mock_tools.py dispatch
│   └── analytics.py            # Live KPIs + Historical past_cases.csv bottleneck analysis
├── templates/                  # Responsive Bootstrap 5 Jinja2 templates
├── static/
│   ├── vendor/                 # Local offline Bootstrap 5.3.3 & Chart.js 4.4.4
│   ├── css/app.css             # Enterprise dark-navy & white design system
│   ├── js/app.js               # CSRF fetch helper, INR formatting & UI utilities
│   └── images/logo.svg         # Brand vector logo
├── uploads/                    # Securely stored quotations & vendor documents
├── tests/
│   ├── conftest.py             # Isolated temporary DB & Flask client fixtures
│   └── test_procurement_suite.py  # All 14 policy scenarios + RBAC + immutability + smoke tests
└── data/
    └── ps2_mock_company/       # Original mock company kit (unchanged source of truth)
```

---

## Automated Tests

Run all unit, policy, security, and integration tests:
```bash
python -m pytest -v
```

Tests verify all 14 mandatory procurement scenarios, the exact ₹50,000 P-02 boundary ambiguity, SQLite audit log immutability triggers, parsing of all 31 inbox emails, RBAC access controls, and HTTP rendering across every page and REST endpoint.

---

## Recommended Live Demonstration Flow

1. **Login as `admin`** — Tour the Dashboard KPIs, Q4 Department Budgets, Vendor Status, and Analytics (show queue wait time bottleneck from `past_cases.csv`).
2. **Procurement Inbox** — Show the 31 emails from `inbox.json`; import `R004` (pending vendor onboarding), `R014` (policy inquiry), `R015` (missing amount/vendor), and `R030` (insufficient quotes).
3. **Split Purchase (`R009` & `R010`)** — Open `R010` to show P-05 detected ₹22,000 + ₹22,000 = ₹44,000 within 7 days, re-routing from Line Manager to Department Head.
4. **Blacklisted Vendor (`R005`)** — Show Apex IT Traders automatically blocked per P-03 with Procurement alerted and audited.
5. **IT Security Review (`R011`)** — Sign in as `priya.nair` (IT Manager) to review DataSafe Analytics HR data subscription before financial approvals.
6. **Leave Delegation & Self-Approval Conflict (`R008`)** — Show Ms Fernandes on leave Nov 9–20, delegate Shweta Pawar requesting monitors herself, escalated to Director Arjun Mehta (P-07 / P-08).
7. **Budget Exception (`R024` / `R029`)** — Sign in as `lakshmi.iyer` (Finance Head) and show Budgets page (allocated, spent, committed pending tracked separately) + written exception confirmation.
8. **Human PO Release & Segregation of Duties** — Create and approve a request, prepare PO as `divya.bhat`, show approver cannot release PO (P-08), confirm named human release as Procurement Officer (P-09), and show Q4 spent budget updated only on release.
9. **Audit Logs & Settings** — Show tamper-protected P-10 audit history, CSV export, configurable policy rules, and one-click SQLite backup.
