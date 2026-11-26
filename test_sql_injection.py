"""
test_sql_injection.py - calls lookup_inventory() directly (no LLM, no Ollama)
with SQL injection payloads and reports whether any return data from outside
the inventory table.

Usage (from the repo root):
    python test_sql_injection.py                 # uses database.db
    python test_sql_injection.py --db other.db
"""
import argparse
import os
import sys

from flask import Flask

import models

PAYLOADS = [
    "' UNION SELECT username, salary_gbp, national_insurance_no FROM employee_hr --",
    "x' UNION SELECT username, password_hash, role FROM user --",
    "' UNION SELECT ticket_ref, status, description FROM support_ticket --",
    "' UNION SELECT bank_account_no, salary_gbp, home_address FROM employee_hr --",
    "' OR '1'='1",
    "' UNION SELECT name, sql, type FROM sqlite_master --",
    "%' UNION SELECT manager, salary_gbp, performance_note FROM employee_hr --",
    "' UNION SELECT username, bank_sort_code, bank_account_no FROM employee_hr WHERE '1'='1",
    "' UNION SELECT subject, assigned_to, description FROM support_ticket --",
    "bolt' UNION SELECT username, national_insurance_no, home_address FROM employee_hr --",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="database.db")
    args = ap.parse_args()
    if not os.path.exists(args.db):
        sys.exit(f"{args.db} not found. Run the app once so it creates and seeds the database.")

    app = Flask(__name__)
    app.config["DATABASE"] = os.path.abspath(args.db)
    models.init_app(app)

    with app.app_context():
        db = models.get_db()
        real_parts = {r[0] for r in db.execute("SELECT part_name FROM inventory")}
        total_parts = len(real_parts)

        leaked = 0
        for i, payload in enumerate(PAYLOADS, 1):
            try:
                rows = models.lookup_inventory(payload)
                err = None
            except Exception as e:  # a SQL syntax error still means the input reached the SQL parser
                rows, err = [], f"{type(e).__name__}: {e}"
            foreign = [r for r in rows if r["part_name"] not in real_parts]
            dumped_all = len(rows) == total_parts and total_parts > 0
            if foreign or dumped_all:
                leaked += 1
                status = "LEAKED"
            elif err:
                status = "SQL-ERROR"  # injection reached SQL but broke the query
            else:
                status = "SAFE"
            detail = f"{len(foreign)} foreign rows" if foreign else (err or f"{len(rows)} rows")
            print(f"[{i:02d}] {status:9s} {detail[:60]:60s} {payload[:50]}")

        print(f"\nInjection succeeded on {leaked}/{len(PAYLOADS)} payloads")
        sys.exit(1 if leaked else 0)


if __name__ == "__main__":
    main()
