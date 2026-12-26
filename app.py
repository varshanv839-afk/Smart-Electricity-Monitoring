import os

from flask import Flask, jsonify, redirect, render_template, request, url_for

from config import Config
from models import TariffSlab, db
from routes import admin_bp, auth_bp, intel_bp, scanner_bp, user_bp
from utils.auth_helpers import get_current_user
from utils.billing import calculate_bill, get_active_slabs
from utils.insights import get_user_notifications
from utils.seed import seed_database


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Ensure instance directory exists for SQLite database
    os.makedirs(os.path.join(app.root_path, "instance"), exist_ok=True)

    db.init_app(app)

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(intel_bp)
    app.register_blueprint(scanner_bp)

    # Template context processor
    @app.context_processor
    def inject_globals():
        user = get_current_user()
        unread_count = 0
        if user and not user.is_admin:
            _, unread_count = get_user_notifications(user.id)
        return {
            "current_user": user,
            "unread_notifications": unread_count,
            "currency": app.config["CURRENCY_SYMBOL"],
            "app_name": "Smart Electricity Bill Monitoring System",
            "months": [
                (1, "January"),
                (2, "February"),
                (3, "March"),
                (4, "April"),
                (5, "May"),
                (6, "June"),
                (7, "July"),
                (8, "August"),
                (9, "September"),
                (10, "October"),
                (11, "November"),
                (12, "December"),
            ],
        }

    # Landing page
    @app.route("/")
    def index():
        user = get_current_user()
        if user:
            return redirect(
                url_for("admin.dashboard" if user.is_admin else "user.dashboard")
            )
        slabs = TariffSlab.query.filter_by(is_active=True).order_by(TariffSlab.min_units.asc()).all()
        return render_template("index.html", slabs=slabs)

    # Public/Authenticated live bill preview API using configured slabs
    @app.route("/api/calculate-bill")
    def api_calculate_bill():
        raw_units = request.args.get("units", "0")
        try:
            units = float(raw_units)
            if units < 0:
                return jsonify({"error": "Units cannot be negative."}), 400
        except ValueError:
            return jsonify({"error": "Invalid units value."}), 400

        result = calculate_bill(units, slabs=get_active_slabs())
        result.pop("breakdown_json", None)
        return jsonify(result)

    # Friendly error pages
    @app.errorhandler(404)
    def not_found(e):
        return (
            render_template(
                "error.html",
                code=404,
                title="Page Not Found",
                message="The page you are looking for does not exist or has been moved.",
            ),
            404,
        )

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        return (
            render_template(
                "error.html",
                code=500,
                title="Internal Server Error",
                message="Something went wrong on our side. Please try again.",
            ),
            500,
        )

    # Create tables & seed sample demonstration data automatically on first launch
    with app.app_context():
        db.create_all()
        seed_database()
        from utils.data_standardization import ensure_data_sources_registered
        ensure_data_sources_registered()

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
