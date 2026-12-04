from flask import Blueprint, redirect, url_for

bp = Blueprint("pages", __name__)


@bp.get("/")
def landing():
    """The app opens straight on the dashboard (single-user mode, no login)."""
    return redirect(url_for("auth.dashboard"))
