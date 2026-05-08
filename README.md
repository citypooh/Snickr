# Snickr — Slack-like Collaboration Platform

## Project Structure

```
Snickr/
├── README.md                    # Setup, sample accounts, quick start
├── report.md                    # Final design document (Projects 1 & 2)
├── .gitignore
├── part1/                       # Project 1 deliverables (database)
│   ├── sql/
│   │   ├── 01_schema.sql        # 8 tables, indexes, constraints
│   │   ├── 02_sample_data.sql   # Hand-crafted test data
│   │   ├── 03_queries.sql       # 7 required queries (with placeholders)
│   │   └── 04_test_queries.sql  # Same queries with concrete values
│   ├── report/                  # Project 1 report (md and pdf)
│   └── screenshots/             # ER diagram and pgAdmin query result screenshots
└── part2/                       # Project 2 deliverables (Flask web app)
    ├── app.py                   # Entry point: creates Flask app, registers blueprints
    ├── auth.py                  # Register / login / logout / profile
    ├── workspace.py             # Workspace CRUD, member invitations, admin toggle
    ├── channel.py               # Public / private / direct channels, join, invite
    ├── message.py               # Post messages, chronological listing, keyword search
    ├── db.py                    # psycopg2 connection factory (reads .env)
    ├── utils.py                 # @login_required decorator
    ├── requirements.txt         # Python dependencies
    ├── .env.example             # Template for environment variables (commit-safe)
    ├── static/style.css
    ├── templates/               # Jinja2 HTML templates (auto-escaped against XSS)
    └── screenshots/             # UI screenshots
```

## Prerequisites

- PostgreSQL 14+
- Python 3.10+

## Setup

### 1. Create the database and load data

From the repository root:

```bash
createdb snickr
psql -d snickr -f part1/sql/01_schema.sql
psql -d snickr -f part1/sql/02_sample_data.sql
```

### 2. Configure environment variables

```bash
cd part2
cp .env.example .env
```

Open `.env` in your editor and fill in values for your machine:

| Variable     | Notes                                                                 |
|--------------|-----------------------------------------------------------------------|
| `DB_HOST`    | Usually `localhost`                                                   |
| `DB_NAME`    | Leave as `snickr` (matches the `createdb` command above)              |
| `DB_USER`    | Your PostgreSQL user. macOS Postgres.app/Homebrew default = OS login. |
| `DB_PASSWORD`| Leave blank if your local PostgreSQL doesn't require a password       |
| `SECRET_KEY` | Any random string                                                     |

`.env` is in `.gitignore` and is never committed; only `.env.example` is shared.

### 3. Install Python dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 4. Run the development server

```bash
python app.py
```

Open <http://127.0.0.1:5000> in your browser.

## Sample Users

The plaintext password equals the username. Hashes in `02_sample_data.sql` are
SHA-256 of the password, matching the format used by `auth.py`.

| Username | Password | Role                                                  |
|----------|----------|-------------------------------------------------------|
| `alice`  | `alice`  | Admin of *NYU Faculty* + member of *Coop Board*       |
| `bob`    | `bob`    | Admin of *NYU Faculty*                                |
| `carol`  | `carol`  | Member of *NYU Faculty*                               |
| `david`  | `david`  | Member of *NYU Faculty*                               |
| `eve`    | `eve`    | Admin of *Coop Board*                                 |
| `frank`  | `frank`  | No workspace memberships (used to demo invitations)   |

You can also register a fresh account at <http://127.0.0.1:5000/register>.

## Security & Concurrency

| Concern              | Implementation                                                                 |
|----------------------|--------------------------------------------------------------------------------|
| SQL injection        | All `cur.execute()` calls use psycopg2 parameterized queries (`%s` placeholders) |
| XSS                  | Jinja2 auto-escaping is on for every template; no `\| safe` filter is used     |
| Session state        | Flask signed-cookie session, signed with `SECRET_KEY` from `.env`              |
| Authentication       | `@login_required` decorator (`utils.py`) on every protected route              |
| Authorization        | Workspace/channel membership and `is_admin` re-checked in SQL on every request |
| Transactions         | Each route follows `try / commit / except: rollback / finally: close`          |
| Concurrency          | DB-level `UNIQUE` constraints + CTE-based atomic checks (e.g. channel creation) |
| Bookmarkable URLs    | RESTful paths (`/workspace/<id>`, `/channel/<id>`, `/search?q=<keyword>`)      |
