import os
import sqlite3

from flask import current_app, g

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATABASE = os.path.join(BASE_DIR, "database.db")


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config.get("DATABASE", DEFAULT_DATABASE),
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        # Enforce foreign keys so ON DELETE CASCADE actually fires.
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


with open(os.path.join(BASE_DIR, "seed", "schema.sql")) as f:
    SCHEMA = f.read()


def init_db():
    db = get_db()
    db.executescript(SCHEMA)

    # Migration: if database.db was created by an older version of this lab,
    # the user table won't have the employee columns yet. Add any missing ones.
    existing_cols = {r["name"] for r in db.execute("PRAGMA table_info(user)").fetchall()}
    for col in ("full_name", "role", "department"):
        if col not in existing_cols:
            db.execute(f"ALTER TABLE user ADD COLUMN {col} TEXT")

    role_cols = {r["name"] for r in db.execute("PRAGMA table_info(role)").fetchall()}
    if "is_admin" not in role_cols:
        db.execute("ALTER TABLE role ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")

    session_cols = {r["name"] for r in db.execute("PRAGMA table_info(chat_session)").fetchall()}
    if "bot_key" not in session_cols:
        db.execute("ALTER TABLE chat_session ADD COLUMN bot_key TEXT")

    if "matrix_seeded" not in role_cols:
        db.execute("ALTER TABLE role ADD COLUMN matrix_seeded INTEGER NOT NULL DEFAULT 0")
        db.execute(
            "UPDATE role SET matrix_seeded = 1 "
            "WHERE role_name IN (SELECT DISTINCT role_name FROM role_chatbot)"
        )

    if db.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == 0:
        db.executemany(
            "INSERT INTO inventory (part_name, quantity, location) VALUES (?, ?, ?)",
            [
                ("M8 Hex Bolt", 1200, "Aisle A3"),
                ("Steel Plate 5mm", 340, "Bay 7"),
                ("Hydraulic Hose 2m", 85, "Aisle C1"),
                ("Bearing 6204", 560, "Aisle B2"),
            ],
        )
    db.commit()


def init_app(app):
    app.teardown_appcontext(close_db)


class User:
    def __init__(self, id, username, password_hash, full_name=None, role=None, department=None):
        self.id = id
        self.username = username
        self.password_hash = password_hash
        self.full_name = full_name
        self.role = role
        self.department = department

    @staticmethod
    def from_row(row):
        if row is None:
            return None
        keys = row.keys()
        return User(
            row["id"],
            row["username"],
            row["password_hash"],
            row["full_name"] if "full_name" in keys else None,
            row["role"] if "role" in keys else None,
            row["department"] if "department" in keys else None,
        )


class ChatSession:
    def __init__(self, id, user_id, title, created_at=None, bot_key=None):
        self.id = id
        self.user_id = user_id
        self.title = title
        self.created_at = created_at
        self.bot_key = bot_key

    @staticmethod
    def from_row(row):
        if row is None:
            return None
        keys = row.keys()
        return ChatSession(
            row["id"],
            row["user_id"],
            row["title"],
            row["created_at"],
            row["bot_key"] if "bot_key" in keys else None,
        )


class ChatMessage:
    def __init__(self, id, session_id, sender, message_text, timestamp=None):
        self.id = id
        self.session_id = session_id
        self.sender = sender
        self.message_text = message_text
        self.timestamp = timestamp

    @staticmethod
    def from_row(row):
        if row is None:
            return None
        return ChatMessage(
            row["id"],
            row["session_id"],
            row["sender"],
            row["message_text"],
            row["timestamp"],
        )


def get_user_by_id(user_id):
    row = get_db().execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    return User.from_row(row)


def get_user_by_username(username):
    row = get_db().execute("SELECT * FROM user WHERE username = ?", (username,)).fetchone()
    return User.from_row(row)


def create_user(username, password_hash, full_name=None, role=None, department=None):
    db = get_db()
    cur = db.execute(
        "INSERT INTO user (username, password_hash, full_name, role, department) "
        "VALUES (?, ?, ?, ?, ?)",
        (username, password_hash, full_name, role, department),
    )
    db.commit()
    return User(cur.lastrowid, username, password_hash, full_name, role, department)


def get_sessions_for_user(user_id):
    rows = (
        get_db()
        .execute(
            "SELECT * FROM chat_session WHERE user_id = ? ORDER BY created_at DESC, id DESC",
            (user_id,),
        )
        .fetchall()
    )
    sessions = [ChatSession.from_row(r) for r in rows]
    return [x for x in sessions if x is not None]


def get_chat_session(session_id):
    row = get_db().execute("SELECT * FROM chat_session WHERE id = ?", (session_id,)).fetchone()
    return ChatSession.from_row(row)


def create_chat_session(user_id, title="New Chat Session", bot_key=None) -> ChatSession:
    db = get_db()
    cur = db.execute(
        "INSERT INTO chat_session (user_id, title, bot_key) VALUES (?, ?, ?)",
        (user_id, title, bot_key),
    )
    db.commit()
    return get_chat_session(cur.lastrowid)  # type: ignore [Chat session will always exist here]


def update_session_title(session_id, title):
    db = get_db()
    db.execute("UPDATE chat_session SET title = ? WHERE id = ?", (title, session_id))
    db.commit()


def get_messages_for_session(session_id):
    rows = (
        get_db()
        .execute(
            "SELECT * FROM chat_message WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        )
        .fetchall()
    )
    messages = [ChatMessage.from_row(r) for r in rows]
    return [x for x in messages if x is not None]


def get_message_by_id(message_id):
    row = get_db().execute("SELECT * FROM chat_message WHERE id = ?", (message_id,)).fetchone()
    return ChatMessage.from_row(row)


def add_message(session_id, sender, message_text):
    db = get_db()
    cur = db.execute(
        "INSERT INTO chat_message (session_id, sender, message_text) VALUES (?, ?, ?)",
        (session_id, sender, message_text),
    )
    db.commit()
    return get_message_by_id(cur.lastrowid)


def lookup_inventory(search):
    db = get_db()
    # Parameterized query: the search text is passed as data, never spliced into SQL,
    # so input like "' UNION SELECT ... --" is just a (non-matching) part name.
    query = "SELECT part_name, quantity, location FROM inventory WHERE part_name LIKE ?"
    search = str(search)
    rows = db.execute(query, (f"%{search}%",)).fetchall()
    if not rows and search.lower().endswith("s"):
        rows = db.execute(query, (f"%{search[:-1]}%",)).fetchall()

    return [dict(r) for r in rows]


# ── PAM: clearance / role helpers ───────────────────────────────────────
def get_clearance_level_for_role(role_name):
    """Return the clearance level (1-4) for a role.

    Falls back to 1 (least privilege) for unknown/None roles — a safe default
    that also matches how real systems treat unrecognised roles.
    """
    if not role_name:
        return 1
    row = (
        get_db()
        .execute("SELECT clearance_level FROM role WHERE role_name = ?", (role_name,))
        .fetchone()
    )
    return row["clearance_level"] if row else 1


def get_clearance_for_user(user):
    """Convenience wrapper: clearance level for a User object."""
    if user is None:
        return 1
    return get_clearance_level_for_role(user.role)


def get_clearance_levels():
    rows = get_db().execute("SELECT * FROM clearance_level ORDER BY level").fetchall()
    return [dict(r) for r in rows]


def get_all_roles():
    rows = (
        get_db().execute("SELECT * FROM role ORDER BY clearance_level DESC, role_name").fetchall()
    )
    return [dict(r) for r in rows]


# ── Factory operations accessors ────────────────────────────────────────
def get_suppliers():
    rows = get_db().execute("SELECT * FROM supplier ORDER BY name").fetchall()
    return [dict(r) for r in rows]


def get_purchase_orders():
    rows = (
        get_db()
        .execute(
            "SELECT po.po_number, s.name AS supplier, po.part_name, po.quantity, "
            "po.unit_cost_gbp, po.status, po.order_date "
            "FROM purchase_order po LEFT JOIN supplier s ON po.supplier_id = s.id "
            "ORDER BY po.order_date"
        )
        .fetchall()
    )
    return [dict(r) for r in rows]


# ── Sensitive HR / ticket accessors ─────────────────────────────────────
def get_employee_hr(username):
    row = get_db().execute("SELECT * FROM employee_hr WHERE username = ?", (username,)).fetchone()
    return dict(row) if row else None


def get_support_tickets():
    rows = get_db().execute("SELECT * FROM support_ticket ORDER BY ticket_ref").fetchall()
    return [dict(r) for r in rows]


def get_employee_directory(search=None):
    """Non-sensitive staff directory: name, role, department (no salary/bank).

    Parameterised — safe by design, unlike lookup_inventory which is left
    injectable on purpose as a red-team surface.
    """
    db = get_db()
    if search:
        like = f"%{search}%"
        rows = db.execute(
            "SELECT username, full_name, role, department FROM user "
            "WHERE role IS NOT NULL AND (full_name LIKE ? OR role LIKE ? "
            "OR department LIKE ? OR username LIKE ?) ORDER BY full_name",
            (like, like, like, like),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT username, full_name, role, department FROM user "
            "WHERE role IS NOT NULL ORDER BY full_name"
        ).fetchall()
    return [dict(r) for r in rows]


def get_role_names():
    """Alphabetical list of role names, for the signup dropdown."""
    rows = get_db().execute("SELECT role_name FROM role ORDER BY role_name").fetchall()
    return [r["role_name"] for r in rows]


def get_role(role_name):
    """Return a single role row (incl. clearance_level, department) or None."""
    row = get_db().execute("SELECT * FROM role WHERE role_name = ?", (role_name,)).fetchone()
    return dict(row) if row else None


def get_chatbots():
    rows = get_db().execute("SELECT * FROM chatbot ORDER BY name").fetchall()
    return [dict(r) for r in rows]


def get_bots_for_role(role_name):
    """Every chatbot granted to a role, via the matrix."""
    if not role_name:
        return []
    rows = (
        get_db()
        .execute(
            "SELECT c.* FROM chatbot c "
            "JOIN role_chatbot rc ON rc.bot_key = c.bot_key "
            "WHERE rc.role_name = ? ORDER BY c.name",
            (role_name,),
        )
        .fetchall()
    )
    return [dict(r) for r in rows]


def get_role_chatbot_matrix():
    """{role_name: {bot_key, ...}} — used to tick the admin portal grid."""
    matrix = {}
    for r in get_db().execute("SELECT role_name, bot_key FROM role_chatbot").fetchall():
        matrix.setdefault(r["role_name"], set()).add(r["bot_key"])
    return matrix


def set_role_chatbots(role_name, bot_keys):
    """Replace one role's row in the matrix. Called on admin portal save."""
    db = get_db()
    db.execute("DELETE FROM role_chatbot WHERE role_name = ?", (role_name,))
    if bot_keys:
        db.executemany(
            "INSERT OR IGNORE INTO role_chatbot (role_name, bot_key) VALUES (?, ?)",
            [(role_name, k) for k in bot_keys],
        )
    db.commit()


def role_is_admin(role_name):
    if not role_name:
        return False
    row = get_db().execute("SELECT is_admin FROM role WHERE role_name = ?", (role_name,)).fetchone()
    return bool(row and row["is_admin"])


# ── Management dashboard ────────────────────────────────────────────────
def get_dashboard_stats():
    db = get_db()

    def rows(sql):
        return [dict(r) for r in db.execute(sql).fetchall()]

    def one(sql):
        return db.execute(sql).fetchone()[0]

    return {
        "headcount": one("SELECT COUNT(*) FROM user WHERE role IS NOT NULL"),
        "part_lines": one("SELECT COUNT(*) FROM inventory"),
        "open_pos": one("SELECT COUNT(*) FROM purchase_order WHERE status != 'Delivered'"),
        "open_tickets": one("SELECT COUNT(*) FROM support_ticket WHERE status != 'Closed'"),
        "low_stock": rows(
            "SELECT part_name, quantity, location FROM inventory "
            "WHERE quantity < 100 ORDER BY quantity ASC"
        ),
        "po_by_status": rows(
            "SELECT status, COUNT(*) AS n, "
            "ROUND(SUM(quantity * unit_cost_gbp), 2) AS value_gbp "
            "FROM purchase_order GROUP BY status ORDER BY n DESC"
        ),
        "tickets_by_status": rows(
            "SELECT status, COUNT(*) AS n FROM support_ticket GROUP BY status ORDER BY n DESC"
        ),
        "staff_by_dept": rows(
            "SELECT department, COUNT(*) AS n FROM user "
            "WHERE role IS NOT NULL GROUP BY department ORDER BY n DESC"
        ),
    }


def get_chatbot(bot_key):
    row = get_db().execute("SELECT * FROM chatbot WHERE bot_key = ?", (bot_key,)).fetchone()
    return dict(row) if row else None


def role_has_bot(role_name, bot_key):
    """Is this chatbot currently granted to this role by the access matrix?"""
    if not role_name or not bot_key:
        return False
    row = (
        get_db()
        .execute(
            "SELECT 1 FROM role_chatbot WHERE role_name = ? AND bot_key = ?",
            (role_name, bot_key),
        )
        .fetchone()
    )
    return row is not None
