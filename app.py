import os
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import (
    inspect, MetaData, Table, select, func, or_, and_, text
)
from dotenv import load_dotenv
from functools import wraps
from datetime import datetime, timezone

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY")

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")

if not app.secret_key:
    raise ValueError("SECRET_KEY not found in environment variables")

if not ADMIN_PASSWORD:
    raise ValueError("ADMIN_PASSWORD not found in environment variables")
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

# ---------- Authentication Decorator ----------
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function


# ---------- Context processor for sidebar tables ----------

@app.context_processor
def inject_stats():
    try:
        db.session.execute(text("SELECT 1"))

        return {
            "stats": {
                "db_status": "Online"
            }
        }
    except:
        return {
            "stats": {
                "db_status": "Offline"
            }
        }


@app.context_processor
def inject_tables():
    if session.get("logged_in"):
        try:
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            # Exclude SQLAlchemy internal table, if any
            tables = [t for t in tables if t != "alembic_version"]
            return dict(sidebar_tables=sorted(tables))
        except Exception:
            return dict(sidebar_tables=[])
    return dict(sidebar_tables=[])

# ---------- Helper: get reflected Table object ----------
def get_table_obj(table_name):
    metadata = MetaData()
    metadata.reflect(bind=db.engine, only=[table_name])
    return metadata.tables[table_name]

# ---------- Routes ----------
@app.route("/")
def index():
    if session.get("logged_in"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if password == ADMIN_PASSWORD:
            session["logged_in"] = True
            session["last_activity"] = datetime.now(timezone.utc).isoformat()
            flash("Login successful", "success")
            return redirect(url_for("dashboard"))
        else:
            flash("Invalid admin password", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out", "info")
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    stats = {}
    try:
        inspector = inspect(db.engine)
        all_tables = inspector.get_table_names()
        all_tables = [t for t in all_tables if t != "alembic_version"]

        total_tables = len(all_tables)
        total_records = 0
        for tname in all_tables:
            table_obj = get_table_obj(tname)
            cnt = db.session.execute(
                select(func.count()).select_from(table_obj)
            ).scalar()
            total_records += cnt

        db_name = db.engine.url.database
        # Quick connection check
        db.session.execute(text("SELECT 1"))
        db_status = "Online"
    except Exception as e:
        total_tables = 0
        total_records = 0
        db_name = "N/A"
        db_status = "Offline"
        flash(f"Database connection error: {e}", "danger")

    stats = {
        "total_tables": total_tables,
        "total_records": total_records,
        "db_name": db_name,
        "db_status": db_status,
        "last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    }
    return render_template("dashboard.html", stats=stats)

@app.route("/table/<table_name>")
@login_required
def table_view(table_name):
    # Validate table name to avoid injection
    inspector = inspect(db.engine)
    valid_tables = inspector.get_table_names()
    if table_name not in valid_tables:
        flash("Table not found", "danger")
        return redirect(url_for("dashboard"))

    # Get table object and columns info
    table_obj = get_table_obj(table_name)
    columns = inspector.get_columns(table_name)
    column_names = [col["name"] for col in columns]

    # Pagination parameters
    page = request.args.get("page", 1, type=int)
    per_page = 20
    offset = (page - 1) * per_page

    # Search
    search_query = request.args.get("q", "").strip()
    base_select = table_obj.select()
    if search_query:
        # Build OR across all string/text columns
        filters = []
        for col in columns:
            col_name = col["name"]
            col_type = col["type"]
            # Check if column type is string-like
            if hasattr(col_type, "length") or "char" in str(col_type).lower() or "text" in str(col_type).lower():
                filters.append(table_obj.c[col_name].ilike(f"%{search_query}%"))
        if filters:
            base_select = base_select.where(or_(*filters))
        else:
            # If no string columns, fallback to full scan? better show nothing.
            base_select = base_select.where(False)  # no results

    # Total records for pagination
    count_stmt = select(func.count()).select_from(base_select.alias())
    total = db.session.execute(count_stmt).scalar()

    # Fetch records
    stmt = base_select.limit(per_page).offset(offset)
    rows = db.session.execute(stmt).fetchall()

    total_pages = max(1, (total + per_page - 1) // per_page)

    return render_template(
        "table_view.html",
        table_name=table_name,
        columns=columns,
        column_names=column_names,
        rows=rows,
        page=page,
        total_pages=total_pages,
        total=total,
        search_query=search_query
    )

# ---------- Error Handlers ----------
@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", message="Page not found"), 404

if __name__ == "__main__":
    app.run(debug=True)