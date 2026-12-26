import re

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from models import User, db
from utils.auth_helpers import get_current_user

auth_bp = Blueprint("auth", __name__)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    user = get_current_user()
    if user:
        return redirect(url_for("admin.dashboard" if user.is_admin else "user.dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        meter_number = request.form.get("meter_number", "").strip().upper()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        budget_raw = request.form.get("monthly_budget_units", "300").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = []
        if not full_name or len(full_name) < 2:
            errors.append("Please enter your full name (at least 2 characters).")
        if not email or not EMAIL_REGEX.match(email):
            errors.append("Please enter a valid email address.")
        if not meter_number or len(meter_number) < 4:
            errors.append("Please enter a valid electricity meter number (min 4 characters).")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters long.")
        if password != confirm_password:
            errors.append("Passwords do not match.")

        try:
            monthly_budget = float(budget_raw) if budget_raw else 300.0
            if monthly_budget <= 0:
                errors.append("Monthly unit target must be greater than zero.")
        except ValueError:
            errors.append("Monthly unit target must be a valid number.")
            monthly_budget = 300.0

        if email and User.query.filter_by(email=email).first():
            errors.append("An account with this email address already exists.")
        if meter_number and User.query.filter_by(meter_number=meter_number).first():
            errors.append("This meter number is already registered to another account.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("auth/register.html", form=request.form)

        new_user = User(
            full_name=full_name,
            email=email,
            role="user",
            meter_number=meter_number,
            phone=phone,
            address=address,
            monthly_budget_units=monthly_budget,
            is_active=True,
        )
        new_user.set_password(password)
        db.session.add(new_user)
        db.session.commit()

        flash("Registration successful! Please log in with your credentials.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form={})


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    user = get_current_user()
    if user:
        return redirect(url_for("admin.dashboard" if user.is_admin else "user.dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        account = User.query.filter_by(email=email, role="user").first()
        if not account or not account.check_password(password):
            flash("Invalid email or password. Please try again.", "danger")
            return render_template("auth/login.html", email=email)

        if not account.is_active:
            flash("Your account has been deactivated. Contact the administrator.", "danger")
            return render_template("auth/login.html", email=email)

        session.clear()
        session.permanent = True
        session["user_id"] = account.id
        session["user_role"] = account.role
        session["user_name"] = account.full_name
        flash(f"Welcome back, {account.full_name}!", "success")
        return redirect(url_for("user.dashboard"))

    return render_template("auth/login.html", email="")


@auth_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    user = get_current_user()
    if user and user.is_admin:
        return redirect(url_for("admin.dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        admin = User.query.filter_by(email=email, role="admin").first()
        if not admin or not admin.check_password(password):
            flash("Invalid administrator credentials.", "danger")
            return render_template("auth/admin_login.html", email=email)

        if not admin.is_active:
            flash("This administrator account is inactive.", "danger")
            return render_template("auth/admin_login.html", email=email)

        session.clear()
        session.permanent = True
        session["user_id"] = admin.id
        session["user_role"] = admin.role
        session["user_name"] = admin.full_name
        flash("Signed in to Administrator Control Panel.", "success")
        return redirect(url_for("admin.dashboard"))

    return render_template("auth/admin_login.html", email="")


@auth_bp.route("/logout")
def logout():
    was_admin = session.get("user_role") == "admin"
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("auth.admin_login" if was_admin else "auth.login"))
