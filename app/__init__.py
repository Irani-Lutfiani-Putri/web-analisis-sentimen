"""Flask application factory. No database schema or UI in foundation stage."""
import logging

from flask import Flask, jsonify, render_template
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import load_config
from app.extensions import db, login_manager, csrf, migrate, limiter
from app.routes.auth import bp as auth_bp
from app.routes.pages import bp as pages_bp
from app.routes.datasets import bp as datasets_bp
from app.routes.preprocessing import bp as preprocessing_bp
from app.routes.labels import bp as labels_bp
from app.routes.classification import bp as classification_bp
from app.routes.training import bp as training_bp
from app.routes.results import bp as results_bp
from app.routes.testing import bp as testing_bp
from app.routes.public import bp as public_bp
from app.routes.uploads import bp as uploads_bp
from app import models  # register tables with SQLAlchemy metadata
from app.single_user import init_single_user



def create_app():
    app = Flask(__name__)
    app.config.update(load_config())
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    # No login/registration pages: every request runs as the single owner
    # account so the existing per-user scoping keeps working unchanged.
    init_single_user(app)

    @app.errorhandler(413)
    def upload_too_large(error):
        return jsonify(status="error", message="Berkas terlalu besar"), 413

    @app.errorhandler(404)
    def page_not_found(error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(error):
        return render_template("errors/500.html"), 500

    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(datasets_bp)
    app.register_blueprint(preprocessing_bp)
    app.register_blueprint(labels_bp)
    app.register_blueprint(classification_bp)
    app.register_blueprint(training_bp)
    app.register_blueprint(results_bp)
    app.register_blueprint(testing_bp)
    app.register_blueprint(public_bp)
    app.register_blueprint(uploads_bp)

    @app.get("/health/db")
    def database_health():
        try:
            db.session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.warning("Database health check failed")
            return jsonify(status="unavailable"), 503
        return jsonify(status="ok"), 200

    app.logger.setLevel(logging.INFO)
    return app
