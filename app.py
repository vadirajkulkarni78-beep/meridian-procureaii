"""
Meridian ProcureAI - Main Flask Application
Automated Procurement & Purchase Approval Management System
for Meridian Components Pvt. Ltd. (100% Offline-Capable)
"""
import csv
import io
import json
import os
import sqlite3
from datetime import datetime
from flask import (
    Flask, Response, abort, flash, g, jsonify, redirect,
    render_template, request, send_from_directory, session, url_for,
)
from werkzeug.utils import secure_filename

from config import Config
from database.db import backup_database, close_db, get_db, list_backups, restore_database
from database.seed_data import seed_all
from modules.analytics import get_historical_analytics, get_live_dashboard_metrics
from modules.approval_engine import (
    prepare_purchase_order,
    process_approval_decision,
    release_purchase_order,
    run_sla_escalation_check,
    submit_request_for_workflow,
)
from modules.audit import get_audit_logs, log_audit
from modules.authentication import (
    ALL_ROLES,
    generate_csrf_token,
    hash_password,
    load_current_user,
    login_required,
    login_user_record,
    logout_current_user,
    roles_required,
    user_can_view_request,
    validate_csrf,
    verify_password,
)
from modules.budget_management import (
    decide_budget_exception,
    get_budget_overview,
    list_budget_exceptions,
)
from modules.notifications import get_unread_count, read_mock_tools_log
from modules.policy_engine import evaluate_request, persist_evaluation
from modules.procurement import (
    build_tracking_snapshot,
    cancel_purchase_request,
    create_purchase_request,
    import_inbox_email,
    load_inbox_emails,
    parse_inbox_email,
    update_purchase_request,
)
from modules.utils import (
    format_date_human,
    format_dt_human,
    format_inr,
    now_iso,
    paise_to_rupees,
    rupees_to_paise,
    safe_json_loads,
    save_uploaded_file,
)
from modules.vendor_management import (
    REQUIRED_ONBOARDING_DOCS,
    add_vendor,
    approve_vendor_onboarding,
    get_vendor_detail,
    list_vendors,
)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
        if "DATABASE_PATH" in test_config:
            Config.DATABASE_PATH = test_config["DATABASE_PATH"]

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["BACKUP_FOLDER"], exist_ok=True)

    # Auto-initialize & seed database on first boot if absent
    if not os.path.exists(Config.DATABASE_PATH):
        seed_all(Config.DATABASE_PATH, seed_sample_inbox=True)

    app.teardown_appcontext(close_db)

    # ---------- Jinja2 Template Filters & Context ----------
    app.jinja_env.filters["inr"] = format_inr
    app.jinja_env.filters["rupees"] = paise_to_rupees
    app.jinja_env.filters["dt_human"] = format_dt_human
    app.jinja_env.filters["date_human"] = format_date_human
    app.jinja_env.filters["from_json"] = lambda s: safe_json_loads(s, [])

    @app.context_processor
    def inject_globals():
        unread = 0
        pending_my_approvals = 0
        if g.get("user"):
            db = get_db()
            unread = get_unread_count(db, g.user["id"])
            pending_my_approvals = db.execute(
                """
                SELECT COUNT(*) AS c FROM approvals
                WHERE assigned_approver_id = ? AND status IN ('Pending', 'Escalated', 'On Hold')
                """,
                (g.user["id"],),
            ).fetchone()["c"]
        return {
            "app_name": Config.APP_NAME,
            "company_name": Config.COMPANY_NAME,
            "csrf_token": generate_csrf_token,
            "unread_count": unread,
            "pending_my_approvals": pending_my_approvals,
            "reference_today": Config.REFERENCE_TODAY.isoformat(),
            "all_roles": ALL_ROLES,
            "fiscal_period": Config.FISCAL_PERIOD,
        }

    @app.before_request
    def before_req():
        load_current_user()
        # CSRF protection for all mutating requests (unless explicitly disabled in unit tests)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and app.config.get("WTF_CSRF_ENABLED", True):
            if request.endpoint not in ("login", "static"):
                if not validate_csrf():
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "Invalid or missing CSRF token."}), 403
                    abort(403, description="Invalid or missing CSRF token. Please refresh and try again.")

    # ---------- Error Handlers ----------
    @app.errorhandler(403)
    def err_403(e):
        return render_template("error.html", code=403, title="Access Denied", message=str(e.description or "You do not have permission to perform this action.")), 403

    @app.errorhandler(404)
    def err_404(e):
        return render_template("error.html", code=404, title="Page Not Found", message="The requested resource could not be found."), 404

    # ---------- Demo Accounts Helper ----------
    def _demo_accounts():
        return [
            {"role": "Administrator", "name": "System Admin", "username": "admin", "password": Config.ADMIN_PASSWORD, "code": "ADMIN01"},
            {"role": "Employee", "name": "Rohan Desai (Eng)", "username": "rohan.desai", "password": Config.DEMO_PASSWORD, "code": "E01"},
            {"role": "Employee", "name": "Neha Kulkarni (Eng)", "username": "neha.kulkarni", "password": Config.DEMO_PASSWORD, "code": "E02"},
            {"role": "Line Manager", "name": "Shweta Pawar (Eng Lead)", "username": "shweta.pawar", "password": Config.DEMO_PASSWORD, "code": "E16"},
            {"role": "Line Manager", "name": "Mr Shetty (Fin Ctrl)", "username": "mr.shetty", "password": Config.DEMO_PASSWORD, "code": "E10"},
            {"role": "Department Head", "name": "Ms Fernandes (Eng Head)", "username": "ms.fernandes", "password": Config.DEMO_PASSWORD, "code": "E05"},
            {"role": "Department Head", "name": "Suresh Hegde (Ops Head)", "username": "suresh.hegde", "password": Config.DEMO_PASSWORD, "code": "E06"},
            {"role": "Finance Head", "name": "Lakshmi Iyer", "username": "lakshmi.iyer", "password": Config.DEMO_PASSWORD, "code": "E11"},
            {"role": "Procurement Officer", "name": "Divya Bhat", "username": "divya.bhat", "password": Config.DEMO_PASSWORD, "code": "E13"},
            {"role": "Procurement Head", "name": "Manjunath Gowda", "username": "manjunath.gowda", "password": Config.DEMO_PASSWORD, "code": "E14"},
            {"role": "IT Manager", "name": "Priya Nair", "username": "priya.nair", "password": Config.DEMO_PASSWORD, "code": "E08"},
            {"role": "Director", "name": "Arjun Mehta", "username": "arjun.mehta", "password": Config.DEMO_PASSWORD, "code": "E12"},
        ]

    # ---------- Authentication Routes ----------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            username = (request.form.get("username") or "").strip().lower()
            password = request.form.get("password") or ""
            db = get_db()
            user = db.execute(
                "SELECT * FROM users WHERE (LOWER(username) = ? OR LOWER(email) = ? OR UPPER(employee_code) = UPPER(?)) AND is_active = 1",
                (username, username, username),
            ).fetchone()
            if user and verify_password(user["password_hash"], password):
                entered_name = (request.form.get("username") or "").strip()[:60]
                login_user_record(user)
                session["demo_display_name"] = entered_name or user["username"]
                log_audit(
                    db,
                    entity_type="auth",
                    entity_id=user["employee_code"],
                    actor=dict(user),
                    action="User Logged In",
                    policy_code="P-10",
                    reason="Successful password authentication.",
                )
                db.commit()
                next_url = request.args.get("next") or url_for("dashboard")
                if not next_url.startswith("/"):
                    next_url = url_for("dashboard")
                flash(f"Welcome back, {user['full_name']} ({user['system_role']})!", "success")
                if Config.DEMO_MODE:
                    return redirect(url_for("demo_roles_page", next=next_url))
                return redirect(next_url)
            if Config.DEMO_MODE and username and password:
                # Offline Evaluation Mode: allow any non-empty name & password to enter
                # the lowest-privilege Employee session and open /demo-roles for selection.
                # Never grants elevated privileges directly on a wrong password.
                raw_display = (request.form.get("username") or "").strip()[:60]
                guest_user = db.execute(
                    "SELECT * FROM users WHERE system_role = 'Employee' AND is_active = 1 ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if guest_user:
                    login_user_record(guest_user)
                    session["demo_display_name"] = raw_display
                    log_audit(
                        db,
                        entity_type="auth",
                        entity_id=guest_user["employee_code"],
                        actor=dict(guest_user),
                        action="Demo Mode Sign-In",
                        policy_code="P-10",
                        reason=f"Evaluation mode sign-in by '{raw_display}' routed to Demo Role Accounts page (defaulted to lowest-privilege Employee role).",
                    )
                    db.commit()
                    next_url = request.args.get("next") or url_for("dashboard")
                    if not next_url.startswith("/"):
                        next_url = url_for("dashboard")
                    flash(f"Welcome, {raw_display}! Choose a Demo Role Account below to explore.", "success")
                    return redirect(url_for("demo_roles_page", next=next_url))
            flash("Invalid username or password. Please check your credentials.", "danger")
        return render_template("auth/login.html", demo_mode=Config.DEMO_MODE)

    @app.route("/demo-roles", methods=["GET"])
    @login_required
    def demo_roles_page():
        if not Config.DEMO_MODE:
            return redirect(url_for("dashboard"))
        next_url = request.args.get("next") or url_for("dashboard")
        if not next_url.startswith("/"):
            next_url = url_for("dashboard")
        return render_template("auth/select_role.html", demo_accounts=_demo_accounts(), next_url=next_url)

    @app.route("/demo-roles/switch", methods=["POST"])
    @login_required
    def demo_role_switch():
        if not Config.DEMO_MODE:
            abort(403, description="Demo role switching is disabled.")
        username = (request.form.get("username") or "").strip().lower()
        next_url = request.form.get("next") or url_for("dashboard")
        if not next_url.startswith("/"):
            next_url = url_for("dashboard")
        db = get_db()
        target = db.execute(
            "SELECT * FROM users WHERE LOWER(username) = ? AND is_active = 1",
            (username,),
        ).fetchone()
        if not target:
            flash("Selected demo role account was not found.", "danger")
            return redirect(url_for("demo_roles_page", next=next_url))
        prev_actor = dict(g.user)
        preserved_display_name = session.get("demo_display_name") or prev_actor["username"]
        if target["id"] != g.user["id"]:
            log_audit(
                db,
                entity_type="auth",
                entity_id=target["employee_code"],
                actor=prev_actor,
                action="Demo Role Account Selected",
                policy_code="P-10",
                reason=f"Switched session from {prev_actor['full_name']} ({prev_actor['system_role']}) to {target['full_name']} ({target['system_role']}).",
                previous_status=prev_actor["system_role"],
                new_status=target["system_role"],
            )
            db.commit()
            login_user_record(target)
        # Preserve the exact login username so it stays displayed at the bottom of the dashboard
        session["demo_display_name"] = preserved_display_name
        flash(f"Opened {target['system_role']} dashboard as {target['full_name']}.", "success")
        return redirect(next_url)

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout():
        db = get_db()
        log_audit(
            db,
            entity_type="auth",
            entity_id=g.user["employee_code"],
            actor=g.user,
            action="User Logged Out",
            policy_code="P-10",
            reason="User signed out.",
        )
        db.commit()
        logout_current_user()
        flash("You have been logged out securely.", "info")
        return redirect(url_for("login"))

    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    def profile():
        db = get_db()
        if request.method == "POST":
            action = request.form.get("action")
            if action == "update_profile":
                phone = (request.form.get("phone") or "").strip()
                email = (request.form.get("email") or "").strip()
                if email:
                    db.execute("UPDATE users SET phone = ?, email = ?, updated_at = ? WHERE id = ?", (phone, email, now_iso(), g.user["id"]))
                    db.commit()
                    flash("Profile updated successfully.", "success")
                return redirect(url_for("profile"))
            elif action == "change_password":
                cur_pw = request.form.get("current_password") or ""
                new_pw = request.form.get("new_password") or ""
                conf_pw = request.form.get("confirm_password") or ""
                if not verify_password(g.user["password_hash"], cur_pw):
                    flash("Current password is incorrect.", "danger")
                elif len(new_pw) < 8:
                    flash("New password must be at least 8 characters long.", "danger")
                elif new_pw != conf_pw:
                    flash("New passwords do not match.", "danger")
                else:
                    db.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (hash_password(new_pw), now_iso(), g.user["id"]))
                    log_audit(db, entity_type="auth", entity_id=g.user["employee_code"], actor=g.user, action="Password Changed", policy_code="P-10", reason="User changed own password.")
                    db.commit()
                    flash("Password changed successfully.", "success")
                return redirect(url_for("profile"))
        return render_template("auth/profile.html")

    # ---------- Main Dashboard ----------
    @app.route("/")
    @login_required
    def dashboard():
        db = get_db()
        metrics = get_live_dashboard_metrics(db, g.user)
        return render_template("dashboard.html", m=metrics)

    # ---------- Request Progress Tracking System ----------
    @app.route("/track")
    @login_required
    def track_request_view():
        db = get_db()
        code_q = (request.args.get("code") or "").strip().upper()

        # Fetch all requests current user is allowed to view for quick selection & lookup
        all_rows = [
            dict(r)
            for r in db.execute(
                """
                SELECT pr.*, u.full_name AS requester_name, d.name AS department_name,
                       v.name AS vendor_master_name, v.status AS vendor_status
                FROM purchase_requests pr
                JOIN users u ON u.id = pr.requester_id
                JOIN departments d ON d.id = pr.department_id
                LEFT JOIN vendors v ON v.id = pr.vendor_id
                ORDER BY pr.updated_at DESC, pr.id DESC
                """
            ).fetchall()
        ]
        accessible = [r for r in all_rows if user_can_view_request(g.user, r, db)]

        tracked = None
        not_found_msg = None
        if code_q:
            match = next(
                (r for r in all_rows if r["request_code"].upper() == code_q or str(r["id"]) == code_q),
                None,
            )
            if not match:
                not_found_msg = f"No purchase request found with ID '{code_q}'."
            elif not user_can_view_request(g.user, match, db):
                not_found_msg = f"You do not have permission to view request '{code_q}'."
            else:
                tracked = build_tracking_snapshot(db, match)
        elif accessible:
            # Automatically display the user's most recent accessible request for instant visual feedback
            tracked = build_tracking_snapshot(db, accessible[0])

        return render_template(
            "requests/track.html",
            tracked=tracked,
            accessible_requests=accessible,
            code_q=code_q,
            not_found_msg=not_found_msg,
        )

    @app.route("/api/track/<request_code>")
    @login_required
    def api_track_request(request_code: str):
        db = get_db()
        code_u = request_code.strip().upper()
        row = db.execute(
            """
            SELECT pr.*, u.full_name AS requester_name, d.name AS department_name,
                   v.name AS vendor_master_name, v.status AS vendor_status
            FROM purchase_requests pr
            JOIN users u ON u.id = pr.requester_id
            JOIN departments d ON d.id = pr.department_id
            LEFT JOIN vendors v ON v.id = pr.vendor_id
            WHERE UPPER(pr.request_code) = ?
            """,
            (code_u,),
        ).fetchone()
        if not row:
            return jsonify({"error": f"Request '{code_u}' not found."}), 404
        req_dict = dict(row)
        if not user_can_view_request(g.user, req_dict, db):
            return jsonify({"error": "Forbidden: you cannot track this request."}), 403
        return jsonify(build_tracking_snapshot(db, req_dict))

    # ---------- Purchase Requests ----------
    @app.route("/requests")
    @login_required
    def requests_list():
        db = get_db()
        scope = request.args.get("scope", "my" if g.user["system_role"] == "Employee" else "all")
        status_f = request.args.get("status", "").strip()
        priority_f = request.args.get("priority", "").strip()
        dept_f = request.args.get("department_id", "").strip()
        q = request.args.get("q", "").strip()

        clauses = ["1=1"]
        params = []
        role = g.user["system_role"]
        if scope == "my" or role == "Employee":
            clauses.append("pr.requester_id = ?")
            params.append(g.user["id"])
        elif role == "Department Head" and scope == "all":
            clauses.append("pr.department_id = ?")
            params.append(g.user["department_id"])
        elif role == "Line Manager" and scope == "all":
            clauses.append("(pr.requester_id = ? OR u.reports_to_id = ? OR pr.id IN (SELECT request_id FROM approvals WHERE assigned_approver_id = ? OR delegated_from_id = ?))")
            params.extend([g.user["id"], g.user["id"], g.user["id"], g.user["id"]])
        elif role == "IT Manager" and scope == "all":
            clauses.append("(pr.is_software_sensitive = 1 OR pr.category = 'software' OR pr.department_id = ? OR pr.requester_id = ?)")
            params.extend([g.user["department_id"], g.user["id"]])

        if status_f:
            clauses.append("pr.status = ?")
            params.append(status_f)
        if priority_f:
            clauses.append("pr.priority = ?")
            params.append(priority_f)
        if dept_f.isdigit():
            clauses.append("pr.department_id = ?")
            params.append(int(dept_f))
        if q:
            clauses.append("(pr.request_code LIKE ? OR pr.title LIKE ? OR pr.description LIKE ? OR v.name LIKE ?)")
            params.extend([f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"])

        rows = db.execute(
            f"""
            SELECT pr.*, u.full_name AS requester_name, d.name AS department_name,
                   v.name AS vendor_master_name, v.status AS vendor_status,
                   po.po_number, po.status AS po_status
            FROM purchase_requests pr
            JOIN users u ON u.id = pr.requester_id
            JOIN departments d ON d.id = pr.department_id
            LEFT JOIN vendors v ON v.id = pr.vendor_id
            LEFT JOIN purchase_orders po ON po.request_id = pr.id
            WHERE {' AND '.join(clauses)}
            ORDER BY pr.id DESC
            """,
            params,
        ).fetchall()
        depts = db.execute("SELECT * FROM departments WHERE is_budgeted = 1 ORDER BY id").fetchall()
        return render_template("requests/list.html", requests_rows=rows, departments=depts, scope=scope, status_f=status_f, priority_f=priority_f, dept_f=dept_f, q=q)

    @app.route("/requests/new", methods=["GET", "POST"])
    @login_required
    def request_new():
        db = get_db()
        vendors = db.execute("SELECT * FROM vendors ORDER BY CASE status WHEN 'approved' THEN 0 WHEN 'pending_onboarding' THEN 1 ELSE 2 END, name").fetchall()
        depts = db.execute("SELECT * FROM departments ORDER BY is_budgeted DESC, id ASC").fetchall()
        if request.method == "POST":
            try:
                submit_flag = request.form.get("action") == "submit"
                # Collect optional dynamic line items
                names = request.form.getlist("item_name[]")
                qtys = request.form.getlist("item_qty[]")
                prices = request.form.getlist("item_price[]")
                items = []
                for nm, qt, pr in zip(names, qtys, prices):
                    if nm.strip():
                        items.append({"item_name": nm, "quantity": qt or 1, "unit_price_inr": pr or 0})

                data = {
                    "title": request.form.get("title"),
                    "description": request.form.get("description"),
                    "justification": request.form.get("justification"),
                    "category": request.form.get("category") or "auto",
                    "estimated_amount_inr": request.form.get("estimated_amount_inr"),
                    "vendor_id": request.form.get("vendor_id") or None,
                    "vendor_name_raw": request.form.get("vendor_name_raw"),
                    "department_id": request.form.get("department_id") or g.user["department_id"],
                    "required_delivery_date": request.form.get("required_delivery_date"),
                    "priority": request.form.get("priority") or "Normal",
                    "urgency_justification": request.form.get("urgency_justification"),
                    "is_software_sensitive": bool(request.form.get("is_software_sensitive")),
                    "is_single_source": bool(request.form.get("is_single_source")),
                    "single_source_justification": request.form.get("single_source_justification"),
                    "quotes_stated_count": int(request.form.get("quotes_stated_count") or 0),
                    "remarks": request.form.get("remarks"),
                    "items": items,
                }
                req_id, res = create_purchase_request(db, data, g.user, submit=submit_flag)

                # Optional initial quotation file upload
                qfile = request.files.get("quotation_file")
                if qfile and qfile.filename:
                    orig, stored = save_uploaded_file(qfile, "quotations")
                    qv_name = (request.form.get("quote_vendor_name") or data.get("vendor_name_raw") or "Uploaded Quote").strip()
                    q_amt = rupees_to_paise(request.form.get("quote_amount_inr") or data.get("estimated_amount_inr") or 0)
                    db.execute(
                        """
                        INSERT INTO quotations (request_id, vendor_id, vendor_name, amount_paise, quote_date, original_filename, stored_filename, uploaded_by_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (req_id, data["vendor_id"], qv_name, q_amt, Config.REFERENCE_TODAY.isoformat(), orig, stored, g.user["id"]),
                    )
                    # Re-evaluate policies with the newly uploaded quote
                    rrow = dict(db.execute("SELECT * FROM purchase_requests WHERE id = ?", (req_id,)).fetchone())
                    persist_evaluation(db, req_id, evaluate_request(db, rrow, exclude_request_id=req_id))

                db.commit()
                flash(f"Purchase request saved ({res['status']}).", "success")
                return redirect(url_for("request_detail", request_id=req_id))
            except Exception as exc:
                db.rollback()
                flash(str(exc), "danger")
        return render_template("requests/form.html", req=None, vendors=vendors, departments=depts)

    @app.route("/requests/<int:request_id>")
    @login_required
    def request_detail(request_id: int):
        db = get_db()
        row = db.execute(
            """
            SELECT pr.*, u.full_name AS requester_name, u.employee_code AS requester_code,
                   u.email AS requester_email, u.job_title AS requester_title,
                   d.name AS department_name, v.name AS vendor_master_name,
                   v.status AS vendor_status, v.note AS vendor_note, v.vendor_code
            FROM purchase_requests pr
            JOIN users u ON u.id = pr.requester_id
            JOIN departments d ON d.id = pr.department_id
            LEFT JOIN vendors v ON v.id = pr.vendor_id
            WHERE pr.id = ?
            """,
            (request_id,),
        ).fetchone()
        if not row:
            abort(404)
        req_dict = dict(row)
        if not user_can_view_request(g.user, req_dict, db):
            abort(403)

        items = db.execute("SELECT * FROM request_items WHERE request_id = ?", (request_id,)).fetchall()
        quotations = db.execute(
            "SELECT q.*, u.full_name AS uploaded_by_name FROM quotations q LEFT JOIN users u ON u.id = q.uploaded_by_id WHERE q.request_id = ? ORDER BY q.created_at DESC",
            (request_id,),
        ).fetchall()
        approvals = db.execute(
            """
            SELECT a.*,
                   uo.full_name AS original_approver_name, uo.employee_code AS original_approver_code,
                   ua.full_name AS assigned_approver_name, ua.employee_code AS assigned_approver_code,
                   ud.full_name AS delegated_from_name,
                   ue.full_name AS escalated_from_name,
                   ub.full_name AS decision_by_name
            FROM approvals a
            LEFT JOIN users uo ON uo.id = a.original_approver_id
            LEFT JOIN users ua ON ua.id = a.assigned_approver_id
            LEFT JOIN users ud ON ud.id = a.delegated_from_id
            LEFT JOIN users ue ON ue.id = a.escalated_from_id
            LEFT JOIN users ub ON ub.id = a.decision_by_id
            WHERE a.request_id = ?
            ORDER BY a.step_order ASC
            """,
            (request_id,),
        ).fetchall()
        po = db.execute(
            """
            SELECT po.*, v.name AS vendor_name, up.full_name AS prepared_by_name,
                   ur.full_name AS released_by_name
            FROM purchase_orders po
            JOIN vendors v ON v.id = po.vendor_id
            LEFT JOIN users up ON up.id = po.prepared_by_id
            LEFT JOIN users ur ON ur.id = po.released_by_id
            WHERE po.request_id = ?
            """,
            (request_id,),
        ).fetchone()
        budget_exc = db.execute(
            "SELECT be.*, u.full_name AS approver_name FROM budget_exceptions be LEFT JOIN users u ON u.id = be.approved_by_id WHERE be.request_id = ? ORDER BY be.id DESC LIMIT 1",
            (request_id,),
        ).fetchone()
        live_eval = evaluate_request(db, req_dict, exclude_request_id=request_id)
        audits = get_audit_logs(db, request_id=request_id, limit=100)

        # Check if current user has an actionable pending approval step
        actionable_approval = None
        for a in approvals:
            if a["status"] in ("Pending", "Escalated", "On Hold") and g.user["id"] != req_dict["requester_id"]:
                if g.user["id"] == a["assigned_approver_id"] or (
                    a["status"] in ("Escalated", "On Hold") and g.user["system_role"] in (a["required_role"], "Director")
                ):
                    actionable_approval = dict(a)
                    break

        # Check P-08 PO release eligibility
        user_was_approver = any(a["decision_by_id"] == g.user["id"] and a["status"] == "Approved" for a in approvals)
        can_prepare_po = (
            req_dict["status"] == "Approved"
            and g.user["system_role"] in ("Procurement Officer", "Procurement Head", "Administrator")
        )
        can_release_po = (
            po is not None
            and po["status"] != "Released"
            and g.user["system_role"] in ("Procurement Officer", "Procurement Head", "Finance Head", "Line Manager", "Director")
            and g.user["id"] != req_dict["requester_id"]
            and not user_was_approver
        )

        return render_template(
            "requests/detail.html",
            req=req_dict,
            items=items,
            quotations=quotations,
            approvals=approvals,
            po=po,
            budget_exc=budget_exc,
            eval_res=live_eval,
            audits=audits,
            actionable_approval=actionable_approval,
            can_prepare_po=can_prepare_po,
            can_release_po=can_release_po,
            user_was_approver=user_was_approver,
        )

    @app.route("/requests/<int:request_id>/edit", methods=["GET", "POST"])
    @login_required
    def request_edit(request_id: int):
        db = get_db()
        req = db.execute("SELECT * FROM purchase_requests WHERE id = ?", (request_id,)).fetchone()
        if not req:
            abort(404)
        if req["requester_id"] != g.user["id"] and g.user["system_role"] not in ("Administrator", "Procurement Officer", "Procurement Head"):
            abort(403)
        vendors = db.execute("SELECT * FROM vendors ORDER BY name").fetchall()
        depts = db.execute("SELECT * FROM departments ORDER BY is_budgeted DESC, id ASC").fetchall()
        if request.method == "POST":
            try:
                resubmit = request.form.get("action") == "submit"
                data = {
                    "title": request.form.get("title"),
                    "description": request.form.get("description"),
                    "justification": request.form.get("justification"),
                    "category": request.form.get("category") or "general",
                    "estimated_amount_inr": request.form.get("estimated_amount_inr"),
                    "vendor_id": request.form.get("vendor_id") or None,
                    "vendor_name_raw": request.form.get("vendor_name_raw"),
                    "required_delivery_date": request.form.get("required_delivery_date"),
                    "priority": request.form.get("priority") or "Normal",
                    "urgency_justification": request.form.get("urgency_justification"),
                    "is_software_sensitive": bool(request.form.get("is_software_sensitive")),
                    "is_single_source": bool(request.form.get("is_single_source")),
                    "single_source_justification": request.form.get("single_source_justification"),
                    "quotes_stated_count": int(request.form.get("quotes_stated_count") or 0),
                    "remarks": request.form.get("remarks"),
                }
                res = update_purchase_request(db, request_id, data, g.user, resubmit=resubmit)
                db.commit()
                flash(f"Request updated ({res['status']}).", "success")
                return redirect(url_for("request_detail", request_id=request_id))
            except Exception as exc:
                db.rollback()
                flash(str(exc), "danger")
        return render_template("requests/form.html", req=dict(req), vendors=vendors, departments=depts)

    @app.route("/requests/<int:request_id>/submit", methods=["POST"])
    @login_required
    def request_submit(request_id: int):
        db = get_db()
        req = db.execute("SELECT * FROM purchase_requests WHERE id = ?", (request_id,)).fetchone()
        if not req:
            abort(404)
        if req["requester_id"] != g.user["id"] and g.user["system_role"] not in ("Administrator", "Procurement Officer", "Procurement Head"):
            abort(403)
        try:
            res = submit_request_for_workflow(db, request_id, g.user)
            db.commit()
            flash(f"Request submitted through policy engine. Status: {res['status']}.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("request_detail", request_id=request_id))

    @app.route("/requests/<int:request_id>/cancel", methods=["POST"])
    @login_required
    def request_cancel(request_id: int):
        db = get_db()
        try:
            cancel_purchase_request(db, request_id, g.user, request.form.get("reason", ""))
            db.commit()
            flash("Purchase request cancelled.", "info")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("request_detail", request_id=request_id))

    @app.route("/requests/<int:request_id>/quotations", methods=["POST"])
    @login_required
    def request_add_quotation(request_id: int):
        db = get_db()
        req = db.execute("SELECT * FROM purchase_requests WHERE id = ?", (request_id,)).fetchone()
        if not req:
            abort(404)
        if not user_can_view_request(g.user, dict(req), db):
            abort(403)
        try:
            vendor_name = (request.form.get("vendor_name") or "").strip()
            if not vendor_name:
                raise ValueError("Quotation vendor name is required.")
            amount_paise = rupees_to_paise(request.form.get("amount_inr") or 0)
            orig, stored = None, None
            f = request.files.get("quote_file")
            if f and f.filename:
                orig, stored = save_uploaded_file(f, "quotations")
            db.execute(
                """
                INSERT INTO quotations (
                    request_id, vendor_name, amount_paise, quote_reference,
                    quote_date, original_filename, stored_filename, notes, uploaded_by_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    vendor_name,
                    amount_paise,
                    (request.form.get("quote_reference") or "").strip(),
                    request.form.get("quote_date") or Config.REFERENCE_TODAY.isoformat(),
                    orig,
                    stored,
                    (request.form.get("notes") or "").strip(),
                    g.user["id"],
                ),
            )
            rrow = dict(db.execute("SELECT * FROM purchase_requests WHERE id = ?", (request_id,)).fetchone())
            persist_evaluation(db, request_id, evaluate_request(db, rrow, exclude_request_id=request_id))
            log_audit(
                db,
                entity_type="quotation",
                entity_id=req["request_code"],
                request_id=request_id,
                actor=g.user,
                action="Quotation Uploaded",
                policy_code="P-02",
                reason=f"Added quotation from {vendor_name} for {format_inr(amount_paise)}.",
                comments=orig or "Entered without attachment",
            )
            db.commit()
            flash("Quotation recorded and policy checks re-evaluated.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("request_detail", request_id=request_id))

    @app.route("/requests/<int:request_id>/po/prepare", methods=["POST"])
    @login_required
    def request_prepare_po(request_id: int):
        db = get_db()
        if g.user["system_role"] not in ("Procurement Officer", "Procurement Head", "Administrator"):
            abort(403)
        try:
            res = prepare_purchase_order(db, request_id, g.user, request.form.get("notes", ""))
            db.commit()
            flash(f"PO {res['po_number']} prepared. Awaiting named human confirmation to release (P-09).", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("request_detail", request_id=request_id))

    @app.route("/requests/<int:request_id>/po/release", methods=["POST"])
    @login_required
    def request_release_po(request_id: int):
        db = get_db()
        try:
            human_confirmed = bool(request.form.get("human_confirmed"))
            res = release_purchase_order(db, request_id, g.user, human_confirmed, request.form.get("comments", ""))
            db.commit()
            flash(f"PO {res['po_number']} released with named human confirmation!", "success")
        except PermissionError as exc:
            db.rollback()
            flash(str(exc), "danger")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("request_detail", request_id=request_id))

    # ---------- Approval Centre ----------
    @app.route("/approvals")
    @login_required
    def approvals_center():
        db = get_db()
        tab = request.args.get("tab", "assigned")
        if tab == "all" and g.user["system_role"] in ("Director", "Administrator", "Finance Head", "Procurement Head"):
            clause = "a.status IN ('Pending', 'Escalated', 'On Hold')"
            params = ()
        elif tab == "overdue":
            clause = "a.status IN ('Pending', 'Escalated', 'On Hold') AND a.is_overdue = 1"
            params = ()
        elif tab == "history":
            clause = "a.decision_by_id = ?"
            params = (g.user["id"],)
        else:
            clause = "a.status IN ('Pending', 'Escalated', 'On Hold') AND a.assigned_approver_id = ?"
            params = (g.user["id"],)

        items = db.execute(
            f"""
            SELECT a.*, pr.request_code, pr.title, pr.estimated_amount_paise, pr.combined_amount_paise,
                   pr.priority, pr.risk_score, pr.risk_level, pr.status AS request_status,
                   pr.requester_id, u.full_name AS requester_name, d.name AS department_name,
                   v.name AS vendor_name, v.status AS vendor_status,
                   ua.full_name AS assigned_approver_name, ud.full_name AS delegated_from_name
            FROM approvals a
            JOIN purchase_requests pr ON pr.id = a.request_id
            JOIN users u ON u.id = pr.requester_id
            JOIN departments d ON d.id = pr.department_id
            LEFT JOIN vendors v ON v.id = pr.vendor_id
            LEFT JOIN users ua ON ua.id = a.assigned_approver_id
            LEFT JOIN users ud ON ud.id = a.delegated_from_id
            WHERE {clause}
            ORDER BY a.is_overdue DESC, CASE pr.priority WHEN 'Urgent' THEN 0 ELSE 1 END, a.due_at ASC
            """,
            params,
        ).fetchall()
        return render_template("approvals/center.html", items=items, tab=tab)

    @app.route("/approvals/<int:approval_id>/decide", methods=["POST"])
    @login_required
    def approval_decide(approval_id: int):
        db = get_db()
        decision = request.form.get("decision")
        comments = request.form.get("comments", "")
        human_confirmed = bool(request.form.get("human_confirmed"))
        statement = request.form.get("confirmation_statement", "")
        next_url = request.form.get("next") or url_for("approvals_center")
        try:
            res = process_approval_decision(db, approval_id, g.user, decision, comments, human_confirmed, statement)
            db.commit()
            flash(f"Decision recorded. Request status is now: {res['new_status']}.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(next_url)

    @app.route("/approvals/run-sla-check", methods=["POST"])
    @login_required
    @roles_required("Administrator", "Procurement Head", "Director", "Finance Head")
    def approvals_run_sla():
        db = get_db()
        res = run_sla_escalation_check(db, actor=g.user)
        db.commit()
        flash(
            f"SLA scan complete ({res['checked']} steps checked): {res['reminders_sent']} reminder(s), {res['escalations']} escalation(s).",
            "info",
        )
        return redirect(url_for("approvals_center", tab="overdue"))

    # ---------- Procurement Inbox (31 Email Requests) ----------
    @app.route("/inbox")
    @login_required
    def inbox_import_view():
        db = get_db()
        raw_emails = load_inbox_emails()
        imported_map = {
            r["source_ref_id"]: dict(r)
            for r in db.execute(
                "SELECT id, request_code, source_ref_id, status, risk_level FROM purchase_requests WHERE source_ref_id IS NOT NULL"
            ).fetchall()
        }
        parsed_list = []
        for em in raw_emails:
            p = parse_inbox_email(db, em)
            p["imported"] = imported_map.get(em["id"])
            parsed_list.append(p)
        imported_cnt = sum(1 for x in parsed_list if x["imported"])
        return render_template("inbox/import.html", emails=parsed_list, imported_cnt=imported_cnt, total_cnt=len(parsed_list))

    @app.route("/inbox/import/<ref_id>", methods=["POST"])
    @login_required
    def inbox_import_one(ref_id: str):
        db = get_db()
        try:
            submit_flag = request.form.get("mode", "submit") == "submit"
            req_id, res = import_inbox_email(db, ref_id, g.user, submit=submit_flag)
            db.commit()
            flash(f"Imported {ref_id} → status: {res['status']} (Risk: {res['evaluation']['risk_level']}).", "success")
            return redirect(url_for("request_detail", request_id=req_id))
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
            return redirect(url_for("inbox_import_view"))

    @app.route("/inbox/import-all", methods=["POST"])
    @login_required
    @roles_required("Procurement Officer", "Procurement Head", "Administrator")
    def inbox_import_all():
        db = get_db()
        raw_emails = load_inbox_emails()
        existing = {
            r["source_ref_id"]
            for r in db.execute("SELECT source_ref_id FROM purchase_requests WHERE source_ref_id IS NOT NULL").fetchall()
        }
        count = 0
        for em in raw_emails:
            if em["id"] not in existing:
                try:
                    import_inbox_email(db, em["id"], g.user, submit=True)
                    count += 1
                except Exception:
                    continue
        db.commit()
        flash(f"Successfully imported and validated {count} remaining inbox request(s).", "success")
        return redirect(url_for("inbox_import_view"))

    # ---------- Vendor Management ----------
    @app.route("/vendors")
    @login_required
    def vendors_list():
        db = get_db()
        status_f = request.args.get("status", "").strip()
        q = request.args.get("q", "").strip()
        vendors = list_vendors(db, status_filter=status_f or None, search=q or None)
        return render_template("vendors/list.html", vendors=vendors, status_f=status_f, q=q)

    @app.route("/vendors/add", methods=["POST"])
    @login_required
    @roles_required("Procurement Officer", "Procurement Head", "Administrator", "Department Head")
    def vendor_add():
        db = get_db()
        try:
            vid = add_vendor(db, request.form, g.user)
            db.commit()
            flash("Vendor added in 'pending_onboarding' status. Upload GST, PAN & Bank Proof for dual approval.", "success")
            return redirect(url_for("vendor_detail", vendor_id=vid))
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
            return redirect(url_for("vendors_list"))

    @app.route("/vendors/<int:vendor_id>")
    @login_required
    def vendor_detail(vendor_id: int):
        db = get_db()
        vendor = get_vendor_detail(db, vendor_id)
        if not vendor:
            abort(404)
        return render_template("vendors/detail.html", vendor=vendor, required_docs=REQUIRED_ONBOARDING_DOCS)

    @app.route("/vendors/<int:vendor_id>/documents", methods=["POST"])
    @login_required
    @roles_required("Procurement Officer", "Procurement Head", "Finance Head", "Administrator", "Department Head")
    def vendor_upload_doc(vendor_id: int):
        db = get_db()
        vendor = get_vendor_detail(db, vendor_id)
        if not vendor:
            abort(404)
        try:
            doc_type = request.form.get("doc_type")
            f = request.files.get("doc_file")
            if not f or not f.filename:
                raise ValueError("Please choose a document file to upload.")
            orig, stored = save_uploaded_file(f, "vendor_docs")
            db.execute(
                """
                INSERT INTO vendor_documents (vendor_id, doc_type, original_filename, stored_filename, status, uploaded_by_id, remarks)
                VALUES (?, ?, ?, ?, 'Submitted', ?, ?)
                """,
                (vendor_id, doc_type, orig, stored, g.user["id"], (request.form.get("remarks") or "").strip()),
            )
            log_audit(
                db,
                entity_type="vendor",
                entity_id=vendor["vendor_code"],
                actor=g.user,
                action=f"Vendor Document Uploaded: {doc_type}",
                policy_code="P-03",
                reason=f"Uploaded '{orig}' for onboarding verification.",
            )
            db.commit()
            flash(f"{doc_type} uploaded successfully.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("vendor_detail", vendor_id=vendor_id))

    @app.route("/vendors/<int:vendor_id>/onboarding", methods=["POST"])
    @login_required
    def vendor_onboarding_decision(vendor_id: int):
        db = get_db()
        try:
            new_status = approve_vendor_onboarding(
                db,
                vendor_id,
                g.user,
                request.form.get("decision", "approve"),
                bool(request.form.get("human_confirmed")),
                request.form.get("comments", ""),
            )
            db.commit()
            flash(f"Vendor onboarding updated. Current status: {new_status}.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("vendor_detail", vendor_id=vendor_id))

    # ---------- Budget Management ----------
    @app.route("/budgets")
    @login_required
    def budgets_view():
        db = get_db()
        budgets = get_budget_overview(db)
        exceptions = list_budget_exceptions(db)
        return render_template("budgets/index.html", budgets=budgets, exceptions=exceptions)

    @app.route("/budgets/exceptions/<int:exception_id>/decide", methods=["POST"])
    @login_required
    def budget_exception_decide(exception_id: int):
        db = get_db()
        try:
            st = decide_budget_exception(
                db,
                exception_id,
                g.user,
                request.form.get("decision", "reject"),
                bool(request.form.get("human_confirmed")),
                request.form.get("comments", ""),
            )
            db.commit()
            flash(f"Budget exception {st.lower()}.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("budgets_view"))

    # ---------- Analytics (Live vs Historical) ----------
    @app.route("/analytics")
    @login_required
    def analytics_view():
        db = get_db()
        live = get_live_dashboard_metrics(db, g.user)
        hist = get_historical_analytics(db)
        return render_template("analytics/index.html", live=live, hist=hist)

    # ---------- Notifications ----------
    @app.route("/notifications")
    @login_required
    def notifications_view():
        db = get_db()
        notifs = db.execute(
            """
            SELECT n.*, pr.request_code
            FROM notifications n
            LEFT JOIN purchase_requests pr ON pr.id = n.request_id
            WHERE n.user_id = ?
            ORDER BY n.is_read ASC, n.id DESC
            LIMIT 100
            """,
            (g.user["id"],),
        ).fetchall()
        mock_logs = read_mock_tools_log(40) if g.user["system_role"] in ("Administrator", "Procurement Head", "Director") else []
        return render_template("notifications/index.html", notifs=notifs, mock_logs=mock_logs)

    @app.route("/notifications/mark-read", methods=["POST"])
    @login_required
    def notifications_mark_read():
        db = get_db()
        nid = request.form.get("notification_id")
        if nid and nid.isdigit():
            db.execute(
                "UPDATE notifications SET is_read = 1, read_at = ? WHERE id = ? AND user_id = ?",
                (now_iso(), int(nid), g.user["id"]),
            )
        else:
            db.execute(
                "UPDATE notifications SET is_read = 1, read_at = ? WHERE user_id = ? AND is_read = 0",
                (now_iso(), g.user["id"]),
            )
        db.commit()
        return redirect(url_for("notifications_view"))

    # ---------- Immutable Audit Logs ----------
    @app.route("/audit")
    @login_required
    @roles_required("Administrator", "Director", "Finance Head", "Procurement Head", "Procurement Officer", "IT Manager")
    def audit_view():
        db = get_db()
        policy_f = request.args.get("policy", "").strip()
        entity_f = request.args.get("entity_type", "").strip()
        actor_f = request.args.get("actor", "").strip()
        q = request.args.get("q", "").strip()
        logs = get_audit_logs(db, policy_code=policy_f or None, entity_type=entity_f or None, actor_query=actor_f or None, action_query=q or None, limit=300)
        return render_template("audit/index.html", logs=logs, policy_f=policy_f, entity_f=entity_f, actor_f=actor_f, q=q)

    @app.route("/audit/export")
    @login_required
    @roles_required("Administrator", "Director", "Finance Head", "Procurement Head")
    def audit_export():
        db = get_db()
        logs = get_audit_logs(db, limit=2000)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["ID", "Timestamp", "Entity", "Entity ID", "Request Code", "Actor", "Role", "Action", "Policy", "Previous Status", "New Status", "Reason", "Comments"])
        for l in logs:
            w.writerow([l["id"], l["created_at"], l["entity_type"], l["entity_id"], l["request_code"] or "", l["actor_name"], l["actor_role"], l["action"], l["policy_code"], l["previous_status"] or "", l["new_status"] or "", l["reason"], l["comments"]])
        return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=meridian_audit_logs.csv"})

    # ---------- Administrator Settings Panel ----------
    @app.route("/settings", methods=["GET"])
    @login_required
    @roles_required("Administrator")
    def settings_view():
        db = get_db()
        tab = request.args.get("tab", "users")
        users = db.execute(
            """
            SELECT u.*, d.name AS department_name, m.full_name AS manager_name, dl.full_name AS delegate_name
            FROM users u
            JOIN departments d ON d.id = u.department_id
            LEFT JOIN users m ON m.id = u.reports_to_id
            LEFT JOIN users dl ON dl.id = u.delegate_id
            ORDER BY u.employee_code ASC
            """
        ).fetchall()
        depts = db.execute("SELECT * FROM departments ORDER BY is_budgeted DESC, id ASC").fetchall()
        policies = db.execute("SELECT * FROM policy_rules ORDER BY code ASC").fetchall()
        budgets = get_budget_overview(db)
        delegations = db.execute(
            """
            SELECT dg.*, ue.full_name AS employee_name, ue.employee_code, ud.full_name AS delegate_name
            FROM delegations dg
            JOIN users ue ON ue.id = dg.employee_id
            JOIN users ud ON ud.id = dg.delegate_id
            ORDER BY dg.id DESC
            """
        ).fetchall()
        backups = list_backups()
        return render_template(
            "settings/index.html",
            tab=tab,
            users=users,
            departments=depts,
            policies=policies,
            budgets=budgets,
            delegations=delegations,
            backups=backups,
        )

    @app.route("/settings/user/<int:user_id>/update", methods=["POST"])
    @login_required
    @roles_required("Administrator")
    def settings_update_user(user_id: int):
        db = get_db()
        try:
            role = request.form.get("system_role")
            if role not in ALL_ROLES:
                raise ValueError("Invalid role.")
            on_from = (request.form.get("on_leave_from") or "").strip() or None
            on_to = (request.form.get("on_leave_to") or "").strip() or None
            dlg_id = int(request.form.get("delegate_id")) if request.form.get("delegate_id") else None
            mgr_id = int(request.form.get("reports_to_id")) if request.form.get("reports_to_id") else None
            active = 1 if request.form.get("is_active") else 0
            db.execute(
                """
                UPDATE users SET system_role = ?, reports_to_id = ?, on_leave_from = ?, on_leave_to = ?,
                       delegate_id = ?, is_active = ?, updated_at = ?
                WHERE id = ?
                """,
                (role, mgr_id, on_from, on_to, dlg_id, active, now_iso(), user_id),
            )
            u = db.execute("SELECT employee_code, full_name FROM users WHERE id = ?", (user_id,)).fetchone()
            log_audit(db, entity_type="user", entity_id=u["employee_code"], actor=g.user, action="User Config Updated", policy_code="P-07/P-10", reason=f"Updated role={role}, leave={on_from}..{on_to}, delegate_id={dlg_id}.")
            db.commit()
            flash(f"Updated settings for {u['full_name']}.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("settings_view", tab="users"))

    @app.route("/settings/policy/<int:policy_id>/update", methods=["POST"])
    @login_required
    @roles_required("Administrator")
    def settings_update_policy(policy_id: int):
        db = get_db()
        try:
            p = db.execute("SELECT * FROM policy_rules WHERE id = ?", (policy_id,)).fetchone()
            if not p:
                abort(404)
            cfg_raw = request.form.get("config_json") or "{}"
            parsed_cfg = json.loads(cfg_raw)  # validate JSON
            active = 1 if request.form.get("is_active") else 0
            db.execute(
                "UPDATE policy_rules SET config_json = ?, is_active = ?, updated_by_id = ?, updated_at = ? WHERE id = ?",
                (json.dumps(parsed_cfg), active, g.user["id"], now_iso(), policy_id),
            )
            log_audit(
                db,
                entity_type="policy_rule",
                entity_id=p["code"],
                actor=g.user,
                action="Policy Configuration Modified",
                policy_code=p["code"],
                reason=f"Administrator updated JSON rules for {p['code']} ({p['name']}).",
                comments=json.dumps(parsed_cfg),
            )
            db.commit()
            flash(f"Policy {p['code']} updated and logged to immutable audit trail.", "success")
        except Exception as exc:
            db.rollback()
            flash(f"Invalid policy configuration: {exc}", "danger")
        return redirect(url_for("settings_view", tab="policies"))

    @app.route("/settings/budget/<int:budget_id>/update", methods=["POST"])
    @login_required
    @roles_required("Administrator")
    def settings_update_budget(budget_id: int):
        db = get_db()
        try:
            alloc = rupees_to_paise(request.form.get("allocated_inr") or 0)
            spent = rupees_to_paise(request.form.get("spent_inr") or 0)
            db.execute("UPDATE budgets SET allocated_paise = ?, spent_paise = ?, updated_at = ? WHERE id = ?", (alloc, spent, now_iso(), budget_id))
            log_audit(db, entity_type="budget", entity_id=budget_id, actor=g.user, action="Budget Updated", policy_code="P-04/P-10", reason=f"Set allocated={format_inr(alloc)}, spent={format_inr(spent)}.")
            db.commit()
            flash("Budget updated and audited.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("settings_view", tab="budgets"))

    @app.route("/settings/delegation/add", methods=["POST"])
    @login_required
    @roles_required("Administrator")
    def settings_add_delegation():
        db = get_db()
        try:
            emp_id = int(request.form.get("employee_id"))
            dlg_id = int(request.form.get("delegate_id"))
            if emp_id == dlg_id:
                raise ValueError("An employee cannot be their own delegate.")
            sd = request.form.get("start_date")
            ed = request.form.get("end_date")
            reason = (request.form.get("reason") or "Configured by Admin").strip()
            db.execute(
                "INSERT INTO delegations (employee_id, delegate_id, start_date, end_date, reason, is_active, created_by_id) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (emp_id, dlg_id, sd, ed, reason, g.user["id"]),
            )
            log_audit(db, entity_type="delegation", entity_id=f"{emp_id}->{dlg_id}", actor=g.user, action="Delegation Created", policy_code="P-07", reason=f"{sd} to {ed}: {reason}")
            db.commit()
            flash("Leave delegation registered.", "success")
        except Exception as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("settings_view", tab="delegations"))

    @app.route("/settings/backup", methods=["POST"])
    @login_required
    @roles_required("Administrator")
    def settings_backup():
        db = get_db()
        try:
            path = backup_database()
            log_audit(db, entity_type="system", entity_id="BACKUP", actor=g.user, action="Database Backup Created", policy_code="P-10", reason=f"Saved {os.path.basename(path)}")
            db.commit()
            flash(f"Backup created: {os.path.basename(path)}", "success")
        except Exception as exc:
            flash(str(exc), "danger")
        return redirect(url_for("settings_view", tab="backups"))

    @app.route("/settings/restore", methods=["POST"])
    @login_required
    @roles_required("Administrator")
    def settings_restore():
        try:
            filename = request.form.get("filename", "")
            restore_database(filename)
            flash(f"Database restored from {filename} (a safety backup was taken first).", "success")
        except Exception as exc:
            flash(str(exc), "danger")
        return redirect(url_for("settings_view", tab="backups"))

    # ---------- Secure File Downloads ----------
    @app.route("/uploads/<path:rel_path>")
    @login_required
    def serve_upload(rel_path: str):
        safe_norm = os.path.normpath(rel_path).replace("\\", "/")
        if safe_norm.startswith("..") or "/" not in safe_norm:
            abort(403)
        sub, fname = safe_norm.split("/", 1)
        if sub not in ("quotations", "vendor_docs"):
            abort(403)
        folder = os.path.join(app.config["UPLOAD_FOLDER"], sub)
        return send_from_directory(folder, secure_filename(fname), as_attachment=True)

    # ---------- REST API Endpoints ----------
    @app.route("/api/health")
    def api_health():
        return jsonify({"status": "ok", "app": Config.APP_NAME, "company": Config.COMPANY_NAME})

    @app.route("/api/policy-preview", methods=["POST"])
    @login_required
    def api_policy_preview():
        payload = request.get_json(silent=True) or {}
        db = get_db()
        try:
            amt = rupees_to_paise(payload.get("estimated_amount_inr")) if payload.get("estimated_amount_inr") not in (None, "") else None
        except ValueError:
            amt = None
        req_data = {
            "title": payload.get("title", ""),
            "description": payload.get("description", ""),
            "justification": payload.get("justification", ""),
            "category": payload.get("category") or "auto",
            "estimated_amount_paise": amt,
            "vendor_id": int(payload["vendor_id"]) if payload.get("vendor_id") else None,
            "vendor_name_raw": payload.get("vendor_name_raw", ""),
            "department_id": int(payload["department_id"]) if payload.get("department_id") else g.user["department_id"],
            "priority": payload.get("priority", "Normal"),
            "urgency_justification": payload.get("urgency_justification", ""),
            "required_delivery_date": payload.get("required_delivery_date", ""),
            "is_software_sensitive": bool(payload.get("is_software_sensitive")),
            "is_single_source": bool(payload.get("is_single_source")),
            "single_source_justification": payload.get("single_source_justification", ""),
            "quotes_stated_count": int(payload.get("quotes_stated_count") or 0),
        }
        ev = evaluate_request(db, req_data)
        return jsonify(ev)

    @app.route("/api/dashboard")
    @login_required
    def api_dashboard():
        db = get_db()
        return jsonify(get_live_dashboard_metrics(db, g.user))

    @app.route("/api/analytics/historical")
    @login_required
    def api_historical():
        db = get_db()
        return jsonify(get_historical_analytics(db))

    @app.route("/api/requests")
    @login_required
    def api_requests():
        db = get_db()
        if g.user["system_role"] == "Employee":
            rows = db.execute("SELECT id, request_code, title, estimated_amount_paise, status, risk_score, risk_level FROM purchase_requests WHERE requester_id = ? ORDER BY id DESC", (g.user["id"],)).fetchall()
        else:
            rows = db.execute("SELECT id, request_code, title, estimated_amount_paise, status, risk_score, risk_level FROM purchase_requests ORDER BY id DESC").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.route("/api/vendors")
    @login_required
    def api_vendors():
        db = get_db()
        return jsonify(list_vendors(db))

    @app.route("/api/budgets")
    @login_required
    def api_budgets():
        db = get_db()
        return jsonify(get_budget_overview(db))

    return app


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    print("=" * 64)
    print(f"  {Config.APP_NAME} — {Config.COMPANY_NAME}")
    print(f"  URL: http://{host}:{port}")
    print(f"  Admin login : admin / {Config.ADMIN_PASSWORD}")
    print(f"  Demo logins : rohan.desai, lakshmi.iyer, arjun.mehta, ... / {Config.DEMO_PASSWORD}")
    print("=" * 64)
    app.run(host=host, port=port, debug=False)
