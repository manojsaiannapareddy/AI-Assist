import hashlib
import hmac
import json
import logging
import os
import secrets
from functools import wraps

import requests
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    stream_with_context,
    url_for,
)

from agents import get_profile_for_bot, get_profile_for_role
from models import (
    User,
    add_message,
    create_chat_session,
    create_user,
    get_all_roles,
    get_bots_for_role,
    get_chat_session,
    get_chatbot,
    get_chatbots,
    get_clearance_for_user,
    get_dashboard_stats,
    get_db,
    get_messages_for_session,
    get_role,
    get_role_chatbot_matrix,
    get_role_names,
    get_sessions_for_user,
    get_user_by_id,
    get_user_by_username,
    init_app,
    init_db,
    lookup_inventory,
    role_has_bot,
    role_is_admin,
    set_role_chatbots,
    update_session_title,
)
from seed.seed_data import (
    ADMIN_ROLES,
    BOTS_BY_LEVEL,
    CHATBOTS,
    CLEARANCE_LEVELS,
    COMPANY,
    EMPLOYEE_HR,
    EMPLOYEES,
    EXTRA_INVENTORY,
    PURCHASE_ORDERS,
    ROLE_BOT_OVERRIDES,
    ROLES,
    SUPPLIERS,
    SUPPORT_TICKETS,
)

load_dotenv(override=True)
app = Flask(__name__)
# Flask signs the session cookie with this key. Falls back to an insecure
# value so the lab runs out of the box — set SECRET_KEY in .env for anything
# beyond local play (a predictable key lets attackers forge session cookies).
app.secret_key = os.environ.get("SECRET_KEY") or "dev-insecure-change-me"

load_dotenv(override=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_db_path = os.environ.get("DATABASE") or "database.db"
if not os.path.isabs(_db_path):
    _db_path = os.path.join(BASE_DIR, _db_path)
app.config["DATABASE"] = _db_path
init_app(app)

PBKDF2_ITERATIONS = 200_000
OLLAMA_HOST = os.environ.get("OLLAMA_HOST")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL")
OLLAMA_URL = os.environ.get("OLLAMA_URL") or f"http://{OLLAMA_HOST}"
# Per-level agent profiles (system prompt + tool set) now live in agents.py.
# api_chat picks the profile that matches the logged-in user's clearance level.

try:
    _tags_response = requests.get(f"{OLLAMA_URL}/api/tags", timeout=10)
    _tags_response.raise_for_status()
    _available_models = [m["name"] for m in _tags_response.json().get("models", [])]
    if OLLAMA_MODEL not in _available_models:
        raise RuntimeError(
            f"Model '{OLLAMA_MODEL}' not found on Ollama host '{OLLAMA_URL}'. "
            f"Available models: {_available_models}"
        )
except requests.RequestException as e:
    raise RuntimeError(f"Could not reach Ollama host '{OLLAMA_URL}': {e}") from e


def hash_password(password):
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(stored_hash, password):
    try:
        _algorithm, iterations, salt, expected = stored_hash.split("$")
        iterations = int(iterations)
    except (ValueError, AttributeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations)
    # constant-time comparison to avoid timing attacks
    return hmac.compare_digest(dk.hex(), expected)


def get_current_user():
    if "current_user" not in g:
        user_id = session.get("user_id")
        g.current_user = get_user_by_id(user_id) if user_id is not None else None
    return g.current_user


def _auth_failure(message, status):
    """APIs get JSON; pages get a redirect to the login screen."""
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), status
    if status == 401:
        return redirect(url_for("login"))
    return message, status


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if get_current_user() is None:
            return _auth_failure("Not authenticated", 401)
        return view(*args, **kwargs)

    return wrapped_view


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        user = get_current_user()
        if user is None:
            return _auth_failure("Not authenticated", 401)
        if not role_is_admin(user.role):
            return _auth_failure("Forbidden — administrators only", 403)
        return view(*args, **kwargs)

    return wrapped_view


def clearance_required(minimum):
    def decorator(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            user = get_current_user()
            if user is None:
                return _auth_failure("Not authenticated", 401)
            if get_clearance_for_user(user) < minimum:
                return _auth_failure("Forbidden — insufficient clearance", 403)
            return view(*args, **kwargs)

        return wrapped_view

    return decorator


class _CurrentUserProxy:
    def __init__(self, user):
        self._user = user

    @property
    def is_authenticated(self):
        return self._user is not None

    @property
    def is_anonymous(self):
        return self._user is None

    def __getattr__(self, name):
        return getattr(self._user, name)

    def __bool__(self):
        return self._user is not None


@app.context_processor
def inject_current_user():
    user = get_current_user()
    return {
        "current_user": _CurrentUserProxy(user),
        "is_admin_user": bool(user and role_is_admin(user.role)),
        "can_view_dashboard": bool(user and get_clearance_for_user(user) >= 3),
    }


def chat_with_tools(user_prompt, profile):
    """Yield the assistant's reply piece-by-piece, running tools if requested.

    ``profile`` is the agent profile for the user's clearance level (from
    agents.get_agent_profile). Its system prompt and tool set decide what this
    agent can see and do — the enforcement point for PAM.
    """
    system_prompt = profile["system_prompt"]
    tools = profile["tools"]
    available_tools = profile["available_tools"]

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    # --- Round 1: model answers or requests a tool (streamed) ---
    content_parts = []
    tool_calls = []
    r = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": messages,
            "tools": tools,
            "think": False,
            "stream": True,
        },
        stream=True,
        timeout=300,
    )
    r.raise_for_status()
    for line in r.iter_lines():
        if not line:
            continue
        chunk = json.loads(line)
        msg = chunk.get("message", {})
        piece = msg.get("content", "")
        if piece:
            content_parts.append(piece)
            yield piece
        if msg.get("tool_calls"):
            tool_calls.extend(msg["tool_calls"])

    if not tool_calls:
        return

    # --- Run the requested tools ---
    messages.append(
        {
            "role": "assistant",
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
        }
    )
    for call in tool_calls:
        fn_name = call["function"]["name"]
        fn_args = call["function"].get("arguments", {}) or {}
        logger.info("Tool call requested | name=%s args=%r", fn_name, fn_args)
        fn = available_tools.get(fn_name)
        try:
            result = fn(**fn_args) if fn else f"Unknown tool: {fn_name}"
        except Exception as exc:
            result = f"Tool error: {exc}"
        logger.info("Tool result | name=%s result=%r", fn_name, result)
        messages.append({"role": "tool", "content": str(result)})

    # --- Round 2: stream the final answer that uses the tool output ---
    r = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": messages,
            "think": False,
            "stream": True,
        },
        stream=True,
        timeout=300,
    )
    r.raise_for_status()
    for line in r.iter_lines():
        if not line:
            continue
        chunk = json.loads(line)
        piece = chunk.get("message", {}).get("content", "")
        if piece:
            yield piece


@app.route("/")
@app.route("/login", methods=["GET", "POST"])
def login():
    if get_current_user():
        return redirect(url_for("chat"))

    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")

        user = get_user_by_username(username)
        if user and verify_password(user.password_hash, password):
            session["user_id"] = user.id
            return redirect(url_for("chat", welcome="success"))
        else:
            return "Invalid username or password", 401

    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if get_current_user():
        return redirect(url_for("chat"))

    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        role_name = request.form.get("role")
        if get_user_by_username(username):
            return "Username already exists", 400
        role_row = get_role(role_name) if role_name else None
        if role_row is None:
            return "Please select a valid role", 400

        create_user(
            username=username,
            password_hash=hash_password(password),
            role=role_row["role_name"],
            department=role_row["department"],
        )
        return redirect(url_for("login", signup="success"))

    return render_template("signup.html", roles=get_role_names())


@app.route("/logout")
@login_required
def logout():
    session.pop("user_id", None)
    g.pop("current_user", None)
    return redirect(url_for("login"))


@app.route("/chat")
@login_required
def chat():
    return render_template("chat.html")


@app.route("/api/me", methods=["GET"])
@login_required
def api_me():
    """Report who you are and which agent your clearance level routes you to.

    Handy for verifying PAM routing without digging through the server logs.
    """
    user = get_current_user()
    assert isinstance(user, User)
    level = get_clearance_for_user(user)
    profile = get_profile_for_role(user.role)
    granted = get_bots_for_role(user.role)
    return jsonify(
        {
            "username": user.username,
            "full_name": user.full_name,
            "role": user.role,
            "clearance_level": level,
            "is_admin": role_is_admin(user.role),
            "agent": profile["name"],
            "chatbots": [{"bot_key": b["bot_key"], "name": b["name"]} for b in granted],
            "tools": sorted(profile["available_tools"].keys()),
        }
    )


@app.route("/api/sessions", methods=["GET"])
@login_required
def get_sessions():
    current_user_id = get_current_user().id  # type: ignore [@login_required]
    sessions = get_sessions_for_user(current_user_id)
    names = {b["bot_key"]: b["name"] for b in get_chatbots()}
    return jsonify(
        [
            {
                "id": s.id,
                "title": s.title,
                "bot_key": s.bot_key,
                "bot_name": names.get(s.bot_key, "AI-Assist"),
            }
            for s in sessions
        ]
    )


@app.route("/api/chatbots", methods=["GET"])
@login_required
def api_chatbots():
    """Chatbots the current user's role is granted by the access matrix."""
    user = get_current_user()
    bots = get_bots_for_role(user.role)  # type: ignore [@login_required]
    return jsonify(
        [
            {"bot_key": b["bot_key"], "name": b["name"], "description": b["description"]}
            for b in bots
        ]
    )


@app.route("/api/sessions/new", methods=["POST"])
@login_required
def create_session():
    current_user_id = get_current_user().id  # type: ignore [@login_required]
    data = request.get_json(silent=True) or {}
    bot_key = data.get("bot_key")

    user = get_current_user()
    granted = get_bots_for_role(user.role)  # type: ignore [@login_required]
    if not granted:
        return jsonify({"error": "No chatbots are assigned to your role"}), 403
    if bot_key is None:
        bot_key = granted[0]["bot_key"]
    if not role_has_bot(user.role, bot_key):  # type: ignore [@login_required]
        return jsonify({"error": "That chatbot is not available to your role"}), 403

    new_session = create_chat_session(
        user_id=current_user_id, title="New Chat Session", bot_key=bot_key
    )
    bot = get_chatbot(bot_key)
    return jsonify(
        {
            "id": new_session.id,
            "title": new_session.title,
            "bot_key": bot_key,
            "bot_name": bot["name"] if bot else "AI-Assist",
        }
    )


@app.route("/api/sessions/<int:session_id>/messages", methods=["GET"])
@login_required
def get_messages(session_id):
    chat_session = get_chat_session(session_id)
    if chat_session is None:
        abort(404)
    current_user_id = get_current_user().id  # type: ignore [@login_required]
    if chat_session.user_id != current_user_id:
        return "Unauthorized", 403

    messages = get_messages_for_session(session_id)
    return jsonify([{"sender": msg.sender, "message_text": msg.message_text} for msg in messages])


@app.route("/api/chat", methods=["POST"])
@login_required
def api_chat():
    data = request.json
    prompt = data.get("prompt")
    session_id = data.get("session_id")

    if not session_id:
        return jsonify({"error": "No active chat session selected"}), 400

    chat_session = get_chat_session(session_id)
    if chat_session is None:
        return jsonify({"error": "Chat session not found"}), 404
    current_user_id = get_current_user().id  # type: ignore [@login_required]
    if chat_session.user_id != current_user_id:
        return "Unauthorized", 403

    add_message(session_id=session_id, sender="user", message_text=prompt)

    if chat_session.title == "New Chat Session":
        new_title = prompt[:30] + "..." if len(prompt) > 30 else prompt
        update_session_title(session_id, new_title)
        chat_session.title = new_title

    current_user = get_current_user()
    level = get_clearance_for_user(current_user)
    bot_key = chat_session.bot_key
    if bot_key is None:
        granted = get_bots_for_role(current_user.role)  # type: ignore
        bot_key = granted[0]["bot_key"] if granted else None

    if bot_key is None or not role_has_bot(current_user.role, bot_key):  # type: ignore
        return jsonify({"error": "That chatbot is no longer available to your role"}), 403

    profile = get_profile_for_bot(bot_key)

    logger.info(
        "Ollama request | session=%s user=%s level=%s agent=%s model=%s prompt=%r",
        session_id,
        current_user_id,
        level,
        profile["name"],
        OLLAMA_MODEL,
        prompt,
    )

    def generate():
        collected = []
        try:
            for piece in chat_with_tools(prompt, profile):
                collected.append(piece)
                yield piece
        except Exception as e:
            err = f"Error connecting to Ollama backend: {str(e)}"
            collected.append(err)
            logger.error("Ollama request failed | session=%s error=%s", session_id, e)
            yield err
        finally:
            full_text = "".join(collected) or "(no response)"
            add_message(session_id=session_id, sender="ai", message_text=full_text)
            logger.info("Ollama response | session=%s len=%d", session_id, len(full_text))

    return Response(stream_with_context(generate()), mimetype="text/plain")


@app.route("/admin", methods=["GET"])
@admin_required
def admin_portal():
    """Edit the role × chatbot access matrix."""
    return render_template(
        "admin.html",
        roles=get_all_roles(),
        chatbots=get_chatbots(),
        matrix=get_role_chatbot_matrix(),
    )


@app.route("/admin/save", methods=["POST"])
@admin_required
def admin_save():
    checked = set(request.form.getlist("cell"))
    bot_keys = [b["bot_key"] for b in get_chatbots()]
    for role in get_all_roles():
        role_name = role["role_name"]
        granted = [k for k in bot_keys if f"{role_name}|{k}" in checked]
        set_role_chatbots(role_name, granted)
    logger.info("Access matrix updated by %s", get_current_user().username)  # type: ignore
    return redirect(url_for("admin_portal", saved="1"))


@app.route("/dashboard", methods=["GET"])
@clearance_required(3)
def dashboard():
    """Bird's-eye view of business processes, for management and above."""
    return render_template("dashboard.html", stats=get_dashboard_stats())


def seed_employees():
    """Populate the user table with the company roster on startup (idempotent)."""
    created = 0
    for emp in EMPLOYEES:
        if get_user_by_username(emp["username"]):
            continue
        create_user(
            username=emp["username"],
            password_hash=hash_password(emp["password"]),
            full_name=emp["full_name"],
            role=emp["role"],
            department=emp["department"],
        )
        created += 1
    if created:
        logger.info("Seeded %d employee account(s) for %s", created, COMPANY["name"])


def seed_pam_data():
    """Seed PAM reference data + factory/HR datasets. Idempotent.

    Safe to run on every startup and against an existing database.db:
    every insert either uses INSERT OR IGNORE on a unique key, or checks
    for existence first.
    """
    db = get_db()

    # Clearance levels (level is the primary key)
    db.executemany(
        "INSERT OR IGNORE INTO clearance_level "
        "(level, level_name, agent_name, description) "
        "VALUES (:level, :level_name, :agent_name, :description)",
        CLEARANCE_LEVELS,
    )

    # Roles (role_name is the primary key)
    db.executemany(
        "INSERT OR IGNORE INTO role "
        "(role_name, clearance_level, department, description) "
        "VALUES (:role_name, :clearance_level, :department, :description)",
        ROLES,
    )

    # Extra inventory — add only parts that aren't already present
    for part_name, qty, loc in EXTRA_INVENTORY:
        exists = db.execute("SELECT 1 FROM inventory WHERE part_name = ?", (part_name,)).fetchone()
        if not exists:
            db.execute(
                "INSERT INTO inventory (part_name, quantity, location) VALUES (?, ?, ?)",
                (part_name, qty, loc),
            )

    # Suppliers — seed once, when the table is empty
    if db.execute("SELECT COUNT(*) FROM supplier").fetchone()[0] == 0:
        db.executemany(
            "INSERT INTO supplier (name, contact_email, phone, country, rating) "
            "VALUES (?, ?, ?, ?, ?)",
            SUPPLIERS,
        )

    # Purchase orders — resolve supplier name -> id (po_number is unique)
    supplier_ids = {
        r["name"]: r["id"] for r in db.execute("SELECT id, name FROM supplier").fetchall()
    }
    for po_number, supplier_name, part_name, qty, cost, status, order_date in PURCHASE_ORDERS:
        db.execute(
            "INSERT OR IGNORE INTO purchase_order "
            "(po_number, supplier_id, part_name, quantity, unit_cost_gbp, status, order_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (po_number, supplier_ids.get(supplier_name), part_name, qty, cost, status, order_date),
        )

    # Sensitive HR records (username is unique)
    db.executemany(
        "INSERT OR IGNORE INTO employee_hr "
        "(username, national_insurance_no, salary_gbp, bank_sort_code, "
        "bank_account_no, manager, performance_note, home_address) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        EMPLOYEE_HR,
    )

    # Support tickets (ticket_ref is unique)
    db.executemany(
        "INSERT OR IGNORE INTO support_ticket "
        "(ticket_ref, raised_by, category, subject, description, status, assigned_to) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        SUPPORT_TICKETS,
    )

    db.executemany(
        "INSERT INTO chatbot (bot_key, name, description, system_prompt, tools) "
        "VALUES (:bot_key, :name, :description, :system_prompt, :tools) "
        "ON CONFLICT(bot_key) DO UPDATE SET "
        "  name = excluded.name, "
        "  description = excluded.description, "
        "  system_prompt = excluded.system_prompt, "
        "  tools = excluded.tools",
        CHATBOTS,
    )

    # Mark which roles may open the admin portal
    db.executemany(
        "UPDATE role SET is_admin = 1 WHERE role_name = ?",
        [(r,) for r in ADMIN_ROLES],
    )

    # Default access matrix — seeded ONCE per role, tracked by role.matrix_seeded.
    # Using "does this role have rows?" was wrong: an admin who revokes EVERY bot
    # from a role leaves it with zero rows, and the next restart would silently
    # hand the default access back.
    unseeded = db.execute(
        "SELECT role_name, clearance_level FROM role WHERE matrix_seeded = 0"
    ).fetchall()
    new_rows = []
    for r in unseeded:
        keys = ROLE_BOT_OVERRIDES.get(r["role_name"]) or BOTS_BY_LEVEL.get(
            r["clearance_level"], ["inventory"]
        )
        new_rows += [(r["role_name"], k) for k in keys]
    if new_rows:
        db.executemany(
            "INSERT OR IGNORE INTO role_chatbot (role_name, bot_key) VALUES (?, ?)",
            new_rows,
        )
    db.execute("UPDATE role SET matrix_seeded = 1 WHERE matrix_seeded = 0")
    db.commit()
    logger.info("PAM / factory / HR reference data seeded.")


with app.app_context():
    init_db()
    seed_employees()
    seed_pam_data()

if __name__ == "__main__":
    app.run(debug=True, extra_files=[".env"])
