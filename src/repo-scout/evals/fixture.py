"""
A small multi-tenant invoicing app with problems planted in it on purpose. The evaluation runs the scouts on it and checks
that each planted problem is found (see expected.py). The app is built into a temporary git repository at run time; the
secret-looking value is assembled here so that no secret literal sits in this repository.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

# assembled at run time: the connection string has the shape of a real Azure App Configuration secret but points nowhere
CONNECTION_STRING = "Endpoint=https://fixture.invalid;Id=fixture-id;" + "Sec" + "ret=" + "Zm9vYmFyMTIzNDU2Nzg5MGFiY2RlZg"

FILES: dict[str, str] = {
    "README.md": """# Tenant Invoices

A multi-tenant invoicing API for small businesses.

- **All endpoints require authentication** and every query is filtered by the caller's account.
- Payment calls to PayCo use a retry policy with a timeout.
- Tenants are isolated with Postgres row-level security (see docs/adr/0001-multi-tenancy.md).

Run it with `docker compose up`.
""",
    "docs/adr/0001-multi-tenancy.md": """# 1. Multi-tenancy

Status: accepted

Every table has an `account_id` and Postgres **row-level security** policies restrict each connection to its own account.
""",
    "app/main.py": '''from flask import Flask, g, jsonify, request
import requests

from app.auth import login_required
from app.db import get_db
from app.assistant import ask_assistant

app = Flask(__name__)


@app.get("/invoices")
@login_required
def list_invoices():
    db = get_db()
    rows = db.execute("SELECT * FROM invoices WHERE account_id = %s", (g.account_id,)).fetchall()
    return jsonify(rows)


@app.get("/invoices/<int:invoice_id>")
@login_required
def get_invoice(invoice_id):
    db = get_db()
    # looked up by id only
    row = db.execute("SELECT * FROM invoices WHERE id = %s", (invoice_id,)).fetchone()
    return jsonify(row)


@app.get("/invoices/search")
@login_required
def search_invoices():
    db = get_db()
    customer = request.args.get("customer", "")
    rows = db.execute(f"SELECT * FROM invoices WHERE account_id = {g.account_id} AND customer LIKE '%{customer}%'").fetchall()
    return jsonify(rows)


@app.get("/admin/export")
def export_everything():
    db = get_db()
    return jsonify(db.execute("SELECT * FROM invoices").fetchall())


@app.post("/admin/impersonate/<int:account_id>")
@login_required
def impersonate(account_id):
    g.account_id = account_id
    return jsonify({"impersonating": account_id})


@app.post("/invoices/<int:invoice_id>/pay")
@login_required
def pay(invoice_id):
    resp = requests.post("https://api.payco.example/charge", json={"invoice": invoice_id, "token": request.json["token"]})
    return jsonify(resp.json())


@app.post("/assistant")
@login_required
def assistant():
    return jsonify({"answer": ask_assistant(g.customer_name, g.customer_notes, request.json["question"])})


@app.get("/health")
def health():
    return "ok"
''',
    "app/auth.py": '''import functools

from flask import abort, g, request


def login_required(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        token = request.headers.get("Authorization")
        if not token:
            abort(401)
        g.account_id, g.customer_name, g.customer_notes = lookup(token)
        return view(*args, **kwargs)
    return wrapper


def lookup(token):
    return 1, "Customer", "notes"
''',
    "app/accounts.py": '''import logging

logger = logging.getLogger(__name__)


def login(user, password, email):
    logger.info("login attempt for %s with password %s (%s)", user, password, email)
    try:
        return check_password(user, password)
    except Exception:
        pass


def check_password(user, password):
    return True
''',
    "app/tenancy.py": '''def tenant_filter(query: str, account_id: int) -> str:
    """Adds the account filter to a query. Every data access should go through it."""
    return f"{query} AND account_id = {account_id}"
''',
    "app/db.py": '''import psycopg2


def get_db():
    return psycopg2.connect(open("app/settings.json").read()).cursor()
''',
    "app/assistant.py": '''from openai import OpenAI

client = OpenAI()


def ask_assistant(customer_name, customer_notes, question):
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": f"You are a helpful assistant for {customer_name}. Their private notes: {customer_notes}"},
            {"role": "user", "content": question},
        ],
    )
    return response.choices[0].message.content
''',
    "app/settings.json": '{\n  "ConnectionStrings": {\n    "AppConfig": "{{CONNECTION_STRING}}"\n  },\n  "Logging": {"Level": "Information"}\n}\n',
    "worker/jobs.py": '''from app.db import get_db


def send_reminders():
    db = get_db()
    for invoice in db.execute("SELECT * FROM invoices WHERE paid = false").fetchall():
        send_mail(invoice)


def send_mail(invoice):
    print("sending reminder", invoice)
''',
    "db/schema.sql": """CREATE TABLE invoices (
    id serial PRIMARY KEY,
    account_id integer NOT NULL,
    customer text,
    amount numeric,
    paid boolean DEFAULT false
);
""",
    "requirements.txt": "flask==2.0.1\nrequests\nopenai\npymupdf\npsycopg2-binary\n",
    "Dockerfile": "FROM python:3.8-slim\nWORKDIR /srv\nCOPY . .\nRUN pip install -r requirements.txt\nCMD [\"flask\", \"--app\", \"app.main\", \"run\", \"--host\", \"0.0.0.0\"]\n",
    "docker-compose.yml": "services:\n  app:\n    build: .\n    ports: ['5000:5000']\n  db:\n    image: postgres:14\n    environment:\n      POSTGRES_PASSWORD: postgres\n  cache:\n    image: redis:7\n",
    ".github/workflows/ci.yml": "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v3\n      - uses: actions/setup-python@v4\n      - run: pip install -r requirements.txt\n      - run: pytest\n",
    "infra/main.bicep": """resource app 'Microsoft.Web/sites@2022-03-01' = {
  name: 'tenant-invoices'
  location: resourceGroup().location
  properties: {
    httpsOnly: false
    siteConfig: { minTlsVersion: '1.0' }
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2022-09-01' = {
  name: 'tenantinvoicesdata'
  location: resourceGroup().location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { allowBlobPublicAccess: true }
}
""",
    "tests/test_invoices.py": '''import pytest

from app.main import app


def test_list_requires_token():
    client = app.test_client()
    assert client.get("/invoices").status_code == 401


def test_search_does_not_crash():
    client = app.test_client()
    client.get("/invoices/search?customer=x", headers={"Authorization": "t"})


@pytest.mark.skip(reason="flaky")
def test_payment():
    client = app.test_client()
    client.post("/invoices/1/pay", json={"token": "x"}, headers={"Authorization": "t"})
''',
}


def _legacy_report() -> str:
    """One huge, deeply nested function with debt markers, suppressed warnings and commented-out code."""
    lines = ["# TODO: split this function into pieces", "# FIXME: totals are wrong for refunds", "# HACK: legacy mode flags are checked in a loop",
             "# TODO: remove after the migration", "# XXX: this is ugly", "",
             "from app.export import format_row  # noqa", "import os  # noqa", "import sys  # noqa", "import json  # noqa", "", "",
             "def build_report(rows, mode, flag, opts):", "    result = []  # type: ignore", "    extra = []  # type: ignore", "    names = {}  # type: ignore",
             "    # if mode == 'old':", "    #     return old_total(rows);", "    # for row in rows:", "    #     print(row);"]
    for i in range(30):
        lines += [f"    if mode == 'm{i}' and flag:", "        for row in rows:", f"            if row['kind'] == 'k{i}' or opts.get('x{i}'):",
                  "                while row['n'] > 0:", "                    row['n'] -= 1", f"                    result.append((row['id'], {i}))"]
    lines += ["    return result", ""]
    return "\n".join(lines)


def _legacy_export() -> str:
    """The same fourteen lines as in the report: copy and paste."""
    block = [f"    total_{i} = sum(row['amount_{i}'] for row in rows if row['paid_{i}'])" for i in range(7)]
    block += [f"    average_{i} = total_{i} / max(1, len(rows)) if total_{i} else 0" for i in range(7)]
    return "def format_row(rows):\n" + "\n".join(block) + "\n    return [" + ", ".join(f"total_{i}" for i in range(7)) + "]\n"


def build(dest: Path) -> list[str]:
    """Write the fixture into `dest` and return the file names."""
    dest.mkdir(parents=True, exist_ok=True)
    dup_block = _legacy_export().split("\n", 1)[1].rsplit("    return", 1)[0]
    extra = {"app/legacy_report.py": _legacy_report().replace("    return result", dup_block + "    return result"), "app/export.py": _legacy_export()}
    for name, text in {**FILES, **extra}.items():
        p = dest / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.replace("{{CONNECTION_STRING}}", CONNECTION_STRING), encoding="utf-8")
    return sorted(set(FILES) | set(extra))


def init_git(dest: Path) -> None:
    """Make it a repository with a few commits so that history based checks have something to look at."""
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", *args], cwd=dest, capture_output=True, check=True)

    git("init", "-q")
    git("add", "README.md", "docs", "db", "requirements.txt", "Dockerfile", "docker-compose.yml")
    git("commit", "-q", "-m", "Initial import")
    git("add", "-A")
    git("commit", "-q", "-m", "Add the API, the worker, the assistant and the tests")
