from flask import Blueprint, render_template

bp = Blueprint("pages", __name__)


@bp.get("/")
def landing():
    """Public introduction page; analysis remains available without login."""
    return render_template("landing.html")
