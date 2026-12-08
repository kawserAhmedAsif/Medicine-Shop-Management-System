from flask import Flask, redirect, session, url_for
from config import Config
from database import close_db, init_db
from modules.auth.routes import auth_bp
from modules.dashboard.routes import dashboard_bp
from modules.inventory.routes import inventory_bp
from modules.reports.routes import reports_bp


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    # Initialize database schema and default accounts
    conn = init_db(app.config["DATABASE_PATH"], seed_defaults=True)
    conn.close()

    app.teardown_appcontext(close_db)

    # Register Kawser Ahmed Asif's blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(reports_bp)

    # Auto-register Esha Khan's Sales blueprint if installed
    try:
        from modules.sales.routes import sales_bp
        app.register_blueprint(sales_bp)
    except ImportError:
        pass

    # Auto-register Joachim Badhon Boiragee's Supplier & Purchase blueprint if installed
    try:
        from modules.purchases.routes import purchases_bp
        app.register_blueprint(purchases_bp)
    except ImportError:
        pass

    @app.context_processor
    def inject_helpers():
        def has_endpoint(endpoint_name: str) -> bool:
            return endpoint_name in app.view_functions

        return {
            "has_endpoint": has_endpoint,
            "current_user": {
                "id": session.get("user_id"),
                "username": session.get("username"),
                "role": session.get("role"),
            }
            if session.get("user_id")
            else None,
        }

    @app.route("/")
    def index():
        if not session.get("user_id"):
            return redirect(url_for("auth.login"))
        role = session.get("role")
        if role == "staff" and "sales.sales_page" in app.view_functions:
            return redirect(url_for("sales.sales_page"))
        if role == "admin":
            return redirect(url_for("auth.manage_users"))
        return redirect(url_for("dashboard.index"))

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(debug=True, host="127.0.0.1", port=5000)
