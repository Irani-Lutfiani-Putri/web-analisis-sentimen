"""Dashboard route. Login and registration pages were removed by the owner:
the app runs in single-user mode (see ``app/single_user.py``)."""
from flask import Blueprint, render_template
from flask_login import current_user, login_required

from app.services.dashboard_service import dashboard_context

bp = Blueprint("auth", __name__)


@bp.get("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard/index.html", **dashboard_context(current_user.id))
