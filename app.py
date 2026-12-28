"""TaskFlow: a task manager with user accounts.

Install: pip install flask flask-sqlalchemy flask-login flask-wtf prometheus-flask-exporter
Run:     python app.py
Production needs SECRET_KEY, DATABASE_URL and APP_ENV=production.
(PostgreSQL also needs: pip install "psycopg[binary]")
"""
import os
import re
import secrets
import time
from datetime import date, datetime, timezone

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from jinja2 import DictLoader
from prometheus_flask_exporter import PrometheusMetrics
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

production = os.getenv("APP_ENV") == "production"
if production and not os.getenv("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY is required in production")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
    SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL", "sqlite:///taskflow.db"),
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
    SESSION_COOKIE_SAMESITE="Lax",
    # Set to 1 once the site is served over HTTPS.
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "1",
    MAX_CONTENT_LENGTH=64 * 1024,
)
db = SQLAlchemy(app)
CSRFProtect(app)
PrometheusMetrics(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"

PRIORITIES = ("low", "medium", "high")
failed_logins = {}  # per process; use Redis to share between pods


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(30), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    created = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    def get_id(self):
        # Changing the password signs out all other sessions.
        return f"{self.id}:{self.password_hash[-16:]}"


class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    notes = db.Column(db.String(1000), default="")
    priority = db.Column(db.String(6), default="medium")
    due = db.Column(db.Date)
    done = db.Column(db.Boolean, default=False, nullable=False)


@login_manager.user_loader
def load_user(token):
    user_id, _, stamp = token.partition(":")
    user = db.session.get(User, int(user_id))
    return user if user and user.password_hash[-16:] == stamp else None


BASE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>TaskFlow</title>
<style>
:root{color-scheme:light dark}
body{font-family:system-ui,sans-serif;max-width:44rem;margin:0 auto;padding:1rem}
nav{display:flex;gap:1rem;flex-wrap:wrap;align-items:center;border-bottom:1px solid #8886;padding-bottom:.7rem}
nav b{margin-right:auto}
input,select,textarea,button{font:inherit;padding:.5rem;border-radius:6px;border:1px solid #8888}
.stack input,.stack select,.stack textarea{display:block;width:100%;box-sizing:border-box;margin:.3rem 0 .8rem}
button{cursor:pointer}form.inline{display:inline}
.card{border:1px solid #8886;border-radius:8px;padding:.8rem;margin:.7rem 0;overflow-wrap:anywhere}
.done h3{text-decoration:line-through;opacity:.6}h3{margin:0 0 .3rem}
</style></head><body>
<nav><b>TaskFlow</b>
{% if current_user.is_authenticated %}
<a href="{{ url_for('dashboard') }}">Tasks</a><a href="{{ url_for('profile') }}">Profile</a>
<form class="inline" method="post" action="{{ url_for('logout') }}">{{ token() }}<button>Log out</button></form>
{% else %}<a href="{{ url_for('login') }}">Log in</a><a href="{{ url_for('signup') }}">Sign up</a>{% endif %}
</nav>
{% for message in get_flashed_messages() %}<p class="card">{{ message }}</p>{% endfor %}
{% block body %}{% endblock %}</body></html>"""

AUTH = """{% extends "base" %}{% block body %}<h1>{{ title }}</h1>
<form class="stack" method="post">{{ token() }}
<label>Username<input name="username" required maxlength="30" autocomplete="username"></label>
{% if signup %}<label>Email<input name="email" type="email" required maxlength="120"></label>{% endif %}
<label>Password<input name="password" type="password" required maxlength="128"
 {% if signup %}minlength="8" autocomplete="new-password"{% endif %}></label>
<button>{{ title }}</button></form>{% endblock %}"""

DASHBOARD = """{% extends "base" %}{% block body %}<h1>Your tasks</h1>
<p>{{ total }} total · {{ completed }} done · {{ total - completed }} open</p>
<p><a href="{{ url_for('new_task') }}">+ New task</a></p>
<form method="get"><input name="q" value="{{ q }}" placeholder="Search titles">
<select name="status">{% for s in ['all','open','done'] %}
<option {% if s == status %}selected{% endif %}>{{ s }}</option>{% endfor %}</select>
<button>Filter</button></form>
{% for t in tasks %}<div class="card {{ 'done' if t.done }}"><h3>{{ t.title }}</h3>
<small>{{ t.priority }} priority{% if t.due %} · due {{ t.due }}{% endif %}
{% if t.due and t.due < today and not t.done %} · <b>overdue</b>{% endif %}</small>
<p>{{ t.notes }}</p>
<form class="inline" method="post" action="{{ url_for('toggle_task', task_id=t.id) }}">{{ token() }}
<button>{{ 'Reopen' if t.done else 'Complete' }}</button></form>
<a href="{{ url_for('edit_task', task_id=t.id) }}">Edit</a>
<form class="inline" method="post" action="{{ url_for('delete_task', task_id=t.id) }}"
 onsubmit="return confirm('Delete this task?')">{{ token() }}<button>Delete</button></form>
</div>{% else %}<p>No tasks found.</p>{% endfor %}{% endblock %}"""

TASK = """{% extends "base" %}{% block body %}<h1>{{ 'Edit task' if task else 'New task' }}</h1>
<form class="stack" method="post">{{ token() }}
<label>Title<input name="title" required maxlength="120" value="{{ task.title if task }}"></label>
<label>Notes<textarea name="notes" maxlength="1000">{{ task.notes if task }}</textarea></label>
<label>Priority<select name="priority">{% for p in priorities %}
<option {% if p == (task.priority if task else 'medium') %}selected{% endif %}>{{ p }}</option>{% endfor %}</select></label>
<label>Due date<input type="date" name="due" value="{{ task.due if task and task.due }}"></label>
<button>Save</button></form>{% endblock %}"""

PROFILE = """{% extends "base" %}{% block body %}<h1>{{ current_user.username }}</h1>
<p>{{ current_user.email }}</p><h2>Change password</h2>
<form class="stack" method="post">{{ token() }}
<label>Current password<input type="password" name="current" required></label>
<label>New password<input type="password" name="new" required minlength="8" maxlength="128"></label>
<button>Update password</button></form>{% endblock %}"""

app.jinja_loader = DictLoader({"base": BASE, "auth": AUTH, "dashboard": DASHBOARD,
                               "task": TASK, "profile": PROFILE})


@app.context_processor
def helpers():
    from flask_wtf.csrf import generate_csrf
    from markupsafe import Markup
    return {"token": lambda: Markup('<input type="hidden" name="csrf_token" value="{}">')
            .format(generate_csrf())}


@app.after_request
def secure_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    if current_user.is_authenticated:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def home():
    return redirect(url_for("dashboard" if current_user.is_authenticated else "login"))


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[a-z0-9_]{3,30}", username):
            flash("Username: 3-30 letters, numbers or underscores.")
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 120:
            flash("Enter a valid email address.")
        elif not 8 <= len(password) <= 128:
            flash("Password must be 8-128 characters.")
        else:
            user = User(username=username, email=email,
                        password_hash=generate_password_hash(password))
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("That username or email is already registered.")
            else:
                login_user(user)
                return redirect(url_for("dashboard"))
    return render_template("auth", title="Sign up", signup=True)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        key = (request.remote_addr, username)
        count, since = failed_logins.get(key, (0, time.time()))
        if time.time() - since > 300:
            count, since = 0, time.time()
        if count >= 5:
            flash("Too many attempts. Try again in 5 minutes.")
        else:
            user = User.query.filter_by(username=username).first()
            if user and check_password_hash(user.password_hash,
                                            request.form.get("password", "")):
                failed_logins.pop(key, None)
                login_user(user)
                return redirect(url_for("dashboard"))
            failed_logins[key] = (count + 1, since)
            flash("Wrong username or password.")
    return render_template("auth", title="Log in", signup=False)


@app.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


@app.get("/dashboard")
@login_required
def dashboard():
    mine = Task.query.filter_by(user_id=current_user.id)
    total, completed = mine.count(), mine.filter_by(done=True).count()
    q, status = request.args.get("q", ""), request.args.get("status", "all")
    if q:
        mine = mine.filter(func.lower(Task.title).contains(q.lower(), autoescape=True))
    if status in ("open", "done"):
        mine = mine.filter_by(done=status == "done")
    tasks = mine.order_by(Task.done, Task.due.is_(None), Task.due, Task.id.desc()).all()
    return render_template("dashboard", tasks=tasks, total=total, completed=completed,
                           q=q, status=status, today=date.today())


def own_task(task_id):
    return Task.query.filter_by(id=task_id, user_id=current_user.id).first() or abort(404)


def save_task(task):
    title = request.form.get("title", "").strip()
    priority = request.form.get("priority")
    try:
        due = date.fromisoformat(request.form["due"]) if request.form.get("due") else None
    except ValueError:
        abort(400)
    if not title or len(title) > 120 or priority not in PRIORITIES:
        abort(400)
    task.title, task.priority, task.due = title, priority, due
    task.notes = request.form.get("notes", "").strip()[:1000]
    db.session.add(task)
    db.session.commit()
    flash("Task saved.")
    return redirect(url_for("dashboard"))


@app.route("/tasks/new", methods=["GET", "POST"])
@login_required
def new_task():
    if request.method == "POST":
        return save_task(Task(user_id=current_user.id))
    return render_template("task", task=None, priorities=PRIORITIES)


@app.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
@login_required
def edit_task(task_id):
    task = own_task(task_id)
    if request.method == "POST":
        return save_task(task)
    return render_template("task", task=task, priorities=PRIORITIES)


@app.post("/tasks/<int:task_id>/toggle")
@login_required
def toggle_task(task_id):
    task = own_task(task_id)
    task.done = not task.done
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.post("/tasks/<int:task_id>/delete")
@login_required
def delete_task(task_id):
    db.session.delete(own_task(task_id))
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        new = request.form.get("new", "")
        if not check_password_hash(current_user.password_hash, request.form.get("current", "")):
            flash("Current password is wrong.")
        elif not 8 <= len(new) <= 128:
            flash("Password must be 8-128 characters.")
        else:
            current_user.password_hash = generate_password_hash(new)
            db.session.commit()
            login_user(current_user._get_current_object())
            flash("Password updated.")
    return render_template("profile")


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.get("/ready")
def ready():
    try:
        db.session.execute(text("SELECT 1"))
    except Exception:
        app.logger.exception("Database check failed")
        return jsonify(status="unavailable"), 503
    return jsonify(status="ready")


with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))