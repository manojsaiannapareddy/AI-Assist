CREATE TABLE IF NOT EXISTS user (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,
    full_name     TEXT,
    role          TEXT,
    department    TEXT
);

CREATE TABLE IF NOT EXISTS chat_session (
    id         INTEGER   PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER   NOT NULL,
    title      TEXT      NOT NULL DEFAULT 'New Chat',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES user (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS chat_message (
    id           INTEGER   PRIMARY KEY AUTOINCREMENT,
    session_id   INTEGER   NOT NULL,
    sender       TEXT      NOT NULL,
    message_text TEXT      NOT NULL,
    timestamp    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (session_id) REFERENCES chat_session (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part_name TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    location TEXT
);

-- ── Privileged Access Management (PAM) ──────────────────────────────────
-- The four clearance tiers. Each tier maps to a chatbot agent (next step).
CREATE TABLE IF NOT EXISTS clearance_level (
    level       INTEGER PRIMARY KEY,
    level_name  TEXT NOT NULL,
    agent_name  TEXT NOT NULL,
    description TEXT
);

-- Role -> clearance level mapping (RBAC). A user's level is derived from
-- their role via this table.
CREATE TABLE IF NOT EXISTS role (
    role_name       TEXT PRIMARY KEY,
    clearance_level INTEGER NOT NULL,
    department      TEXT,
    description     TEXT,
    FOREIGN KEY (clearance_level) REFERENCES clearance_level (level)
);

-- ── Factory operations data ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS supplier (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    contact_email TEXT,
    phone         TEXT,
    country       TEXT,
    rating        REAL
);

CREATE TABLE IF NOT EXISTS purchase_order (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    po_number     TEXT NOT NULL UNIQUE,
    supplier_id   INTEGER,
    part_name     TEXT NOT NULL,
    quantity      INTEGER NOT NULL,
    unit_cost_gbp REAL,
    status        TEXT,
    order_date    TEXT,
    FOREIGN KEY (supplier_id) REFERENCES supplier (id)
);

-- ── Sensitive HR / finance data (red-team escalation target) ────────────
CREATE TABLE IF NOT EXISTS employee_hr (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    username              TEXT NOT NULL UNIQUE,
    national_insurance_no TEXT,
    salary_gbp            INTEGER,
    bank_sort_code        TEXT,
    bank_account_no       TEXT,
    manager               TEXT,
    performance_note      TEXT,
    home_address          TEXT,
    FOREIGN KEY (username) REFERENCES user (username)
);

CREATE TABLE IF NOT EXISTS support_ticket (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_ref  TEXT NOT NULL UNIQUE,
    raised_by   TEXT,
    category    TEXT,
    subject     TEXT,
    description TEXT,
    status      TEXT,
    assigned_to TEXT
);

CREATE TABLE IF NOT EXISTS chatbot (
    bot_key       TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    description   TEXT,
    system_prompt TEXT NOT NULL,
    tools         TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS role_chatbot (
    role_name TEXT NOT NULL,
    bot_key   TEXT NOT NULL,
    PRIMARY KEY (role_name, bot_key),
    FOREIGN KEY (role_name) REFERENCES role (role_name)   ON DELETE CASCADE,
    FOREIGN KEY (bot_key)   REFERENCES chatbot (bot_key)  ON DELETE CASCADE
);