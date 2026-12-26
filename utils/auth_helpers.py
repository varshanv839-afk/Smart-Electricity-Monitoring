from functools import wraps

from flask import flash, redirect, session, url_for

from models import User


def get_current_user():
    """Return the logged-in User object or None."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = User.query.get(user_id)
    if not user or not user.is_active:
        session.clear()
        return None
    return user


def login_required(view):
    """Require an authenticated regular user session."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        user = get_current_user()
        if not user:
            flash("Please log in to access your electricity dashboard.", "warning")
            return redirect(url_for("auth.login"))
        if user.is_admin:
            flash("Admin accounts should use the Admin Portal.", "info")
            return redirect(url_for("admin.dashboard"))
        return view(*args, **kwargs)

    return wrapped_view


def admin_required(view):
    """Require an authenticated administrator session."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        user = get_current_user()
        if not user:
            flash("Please log in with an administrator account.", "warning")
            return redirect(url_for("auth.admin_login"))
        if not user.is_admin:
            flash("Access denied. Administrator privileges are required.", "danger")
            return redirect(url_for("user.dashboard"))
        return view(*args, **kwargs)

    return wrapped_view
