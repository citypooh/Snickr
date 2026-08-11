# Snickr

A Slack-like collaboration platform where every authorization decision is a SQL predicate.

Snickr provides workspaces, public/private/direct channels, message history, an invitation
lifecycle, and keyword search across everything a user is allowed to read. It runs on a
hand-designed PostgreSQL schema with a thin Flask layer on top — no ORM, no cached permission
table, and no database-side row-level security. Instead, every request re-derives what the caller
may see by joining through the membership tables, which means a bookmarked or shared URL can never
become a privilege escalation.

**Stack:** Python · Flask · Jinja2 · psycopg2 · PostgreSQL

---

## Screenshots

Workspaces the signed-in user actually belongs to — the list is a join against `workspace_members`,
so it is impossible to see a workspace you were never added to.

![Workspace list](part2/screenshots/2_Workspace_list.png)

Inside a workspace: channels filtered by visibility rules, and members with their admin badges.
Public channels are listed for every workspace member; private channels and DMs appear only if the
caller has a row in `channel_members`.

![Workspace detail](part2/screenshots/3_workspace_detail.png)

A channel reads its messages through a composite index on `(channel_id, posted_at)`, so the
chronological listing stays an index-range scan rather than a sort. Message bodies are rendered
through Jinja2 auto-escaping, so `<img src=x onerror=alert(1)>` lands in the page as inert text.

![Channel messages](part2/screenshots/4_Channel_messages.png)

Search is the clearest demonstration of the access model. `alice` gets four hits for
`perpendicular`; `eve` opening the exact same URL gets two, because the query re-derives each
user's authorization from the membership tables at request time.

![Search results](part2/screenshots/5_Search_results.png)

<details>
<summary>More screens</summary>

The login page, the only public entry point besides `/register`. A failed attempt reports a generic
message that does not reveal which of the two fields was wrong, so it cannot be used to enumerate
usernames.

![Login](part2/screenshots/1_Login_page.png)

The invitation form renders only for workspace admins, and the POST handler re-checks `is_admin`
server-side. An invitation may target an email address that has no account yet, in which case
`invitee_id` stays NULL and only `invitee_email` is recorded.

![Workspace invite](part2/screenshots/6_Workspace_invite.png)

</details>

---

## How access control works

The rule is that a user may read a message only if they belong to both the channel and its parent
workspace. Rather than caching that answer anywhere, it is written directly into the query:

```sql
SELECT m.message_id, m.posted_at, w.name, c.name, c.type, sender.username, m.body
FROM   messages   m
JOIN   channels   c      ON c.channel_id   = m.channel_id
JOIN   workspaces w      ON w.workspace_id = c.workspace_id
JOIN   users      sender ON sender.user_id = m.sender_id
WHERE  m.body ILIKE %s
AND    EXISTS (SELECT 1 FROM channel_members cm
               WHERE cm.channel_id = c.channel_id AND cm.user_id = %s)
AND    EXISTS (SELECT 1 FROM workspace_members wm
               WHERE wm.workspace_id = w.workspace_id AND wm.user_id = %s);
```

Three consequences follow from never caching the result:

- If an admin removes someone from a workspace, that user's open tab loses access on its next page
  load. There is no stale session state that keeps them in.
- A channel or search URL is safe to share. The recipient's own `user_id` is substituted, so they
  see their own authorized subset — or a 403 — never yours.
- The web tier holds no per-user state beyond the signed session cookie, so it can be scaled
  horizontally without session affinity.

---

## Data model

Eight tables, five explicit indexes, all created by one transactional script that drops in
reverse-dependency order so the loader is idempotent.

![ER diagram](part1/screenshots/er_diagram_chen.png)

| Table | Primary key | Notable constraints |
|-------|-------------|---------------------|
| `users` | `user_id` | UNIQUE on `email`, `username`; CHECK on email format |
| `workspaces` | `workspace_id` | UNIQUE on `name`; FK `created_by` → `users` |
| `workspace_members` | (`workspace_id`, `user_id`) | `is_admin` flag; CASCADE on both FKs |
| `workspace_invitations` | `invitation_id` | status CHECK; UNIQUE(`workspace_id`, `invitee_email`, `status`) |
| `channels` | `channel_id` | type CHECK; UNIQUE(`workspace_id`, `name`) |
| `channel_members` | (`channel_id`, `user_id`) | CASCADE on both FKs |
| `channel_invitations` | `invitation_id` | status CHECK; UNIQUE(`channel_id`, `invitee_id`, `status`) |
| `messages` | `message_id` | non-empty body CHECK; index on (`channel_id`, `posted_at`) |

A few design decisions worth calling out:

**One table for all three channel types.** `channels.type` is `'public' | 'private' | 'direct'`, and
membership always goes through `channel_members`. Listings, search, and message retrieval therefore
need no per-type special cases. Direct channels get a canonical name computed from both usernames
sorted alphabetically (`dm:alice-carol`), so the same two people can never end up with two separate
DM channels.

**Deletion policies chosen per relationship, not globally.** Memberships and messages CASCADE so
deleting a container cleans up after itself. Authorship columns (`messages.sender_id`,
`workspaces.created_by`, `channels.created_by`) are RESTRICT so history cannot vanish silently —
deleting a user who ever posted fails loudly and forces an explicit decision.
`workspace_invitations.invitee_id` is SET NULL, keeping the audit row while clearing the reference.

**Invitations are first-class rows with a lifecycle,** not a transient signal. They carry
`pending / accepted / declined` plus timestamps and survive the response, which is what makes
"invited more than five days ago and still not joined" answerable at all.

**Administrators are a role, not an entity.** A boolean on `workspace_members` keeps the schema
compact and avoids duplicating the membership relation; a workspace can have any number of admins.

---

## The seven queries

`part1/sql/03_queries.sql` holds the parameterized versions and `04_test_queries.sql` the same
queries with concrete values, which is what produced the result screenshots in
`part1/screenshots/`.

| # | Query | Surfaced in the app as |
|---|-------|------------------------|
| 1 | Create a user account | `auth.register` |
| 2 | Create a public channel, authorization checked atomically | `channel.create` |
| 3 | List workspace administrators | admin badges in `workspace.detail` |
| 4 | Per-channel count of pending invites older than five days | SQL only |
| 5 | All messages in a channel, chronological | `message.detail` |
| 6 | All messages posted by one user | SQL only |
| 7 | Keyword search restricted to authorized content | `message.search` |

Query 2 is the pattern the application reuses for anything that must not half-happen:

```sql
WITH new_channel AS (
  INSERT INTO channels (workspace_id, name, type, created_by)
  SELECT :workspace_id, :'channel_name', 'public', :user_id
  WHERE EXISTS (SELECT 1 FROM workspace_members
                WHERE workspace_id = :workspace_id AND user_id = :user_id)
  RETURNING channel_id
)
INSERT INTO channel_members (channel_id, user_id)
SELECT channel_id, :user_id FROM new_channel;
```

The `WHERE EXISTS` performs the authorization check inside the write itself: a non-member produces
zero rows from the CTE, so the dependent insert also writes nothing. Because both statements are one
transaction, a crash between them can never leave a channel with no members behind.

---

## Security and concurrency

| Concern | Implementation |
|---------|----------------|
| SQL injection | Every `cur.execute()` uses psycopg2 bind parameters; no f-strings, `%`-formatting, or concatenation ever builds SQL |
| XSS | Jinja2 auto-escaping on every template; the `\| safe` filter is never applied to user data |
| Session state | Flask signed-cookie session holding only `user_id` and `username`, signed with `SECRET_KEY` from `.env` |
| Authentication | `@login_required` decorator (`part2/utils.py`) on every protected route |
| Authorization | Workspace/channel membership and `is_admin` re-checked in SQL on every request |
| Transactions | Multi-step writes run as one CTE statement inside an explicit `BEGIN` / `COMMIT` |
| Concurrency | MVCC for concurrent readers; UNIQUE constraints reject duplicate invitations and channel names |
| Bookmarkable URLs | RESTful paths (`/workspace/<id>`, `/channel/<id>`, `/search?q=<keyword>`) re-authorized per request |

---

## Getting started

Requires PostgreSQL 14+ and Python 3.10+.

**1. Create the database and load the sample data.** From the repository root:

```bash
createdb snickr
psql -d snickr -f part1/sql/01_schema.sql
psql -d snickr -f part1/sql/02_sample_data.sql
```

**2. Configure the environment.**

```bash
cd part2
cp .env.example .env
```

| Variable | Notes |
|----------|-------|
| `DB_HOST` | Usually `localhost` |
| `DB_NAME` | `snickr`, matching the `createdb` above |
| `DB_USER` | Your PostgreSQL user. On a Homebrew or Postgres.app install this is your OS login |
| `DB_PASSWORD` | Leave blank if your local server does not require one |
| `SECRET_KEY` | Any random string. Generate one with `python -c "import secrets; print(secrets.token_hex(32))"` |

`.env` is gitignored; only `.env.example` is committed.

**3. Install and run.**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Then open <http://127.0.0.1:5000>.

### Sample accounts

Each account's password is its username. The stored hashes in `02_sample_data.sql` are SHA-256
digests matching the format `auth.py` computes at login.

| Username | Password | Role |
|----------|----------|------|
| `alice` | `alice` | Admin of *NYU Faculty*, member of *Coop Board* |
| `bob` | `bob` | Admin of *NYU Faculty* |
| `carol` | `carol` | Member of *NYU Faculty* |
| `david` | `david` | Member of *NYU Faculty* |
| `eve` | `eve` | Admin of *Coop Board* |
| `frank` | `frank` | No memberships — useful for watching authorization checks reject a write |

The sample data is hand-built rather than generated, so the interesting cases all appear at once:
the keyword `perpendicular` is planted in five messages spanning public, private, and a channel
`alice` cannot see, and the channel invitations deliberately straddle the five-day threshold in both
directions.

To see the access model in action, search `perpendicular` as `alice`, then log in as `eve` and open
the same URL.

---

## Repository layout

```
Snickr/
├── report.md                     # Full design document
├── part1/                        # Database layer
│   ├── sql/
│   │   ├── 01_schema.sql         # 8 tables, 5 indexes, all constraints
│   │   ├── 02_sample_data.sql    # Hand-crafted test data
│   │   ├── 03_queries.sql        # The 7 queries, parameterized
│   │   └── 04_test_queries.sql   # The same queries with concrete values
│   ├── report/                   # Database design write-up
│   └── screenshots/              # ER diagram and pgAdmin query results
└── part2/                        # Flask web application
    ├── app.py                    # Entry point, blueprint registration
    ├── auth.py                   # Register / login / logout / profile
    ├── workspace.py              # Workspace list, detail, create, invite, admin toggle
    ├── channel.py                # Public, private, and direct channels; join; invite
    ├── message.py                # Message posting, channel view, keyword search
    ├── db.py                     # psycopg2 connection factory reading .env
    ├── utils.py                  # @login_required decorator
    ├── requirements.txt          # Flask, psycopg2-binary, python-dotenv
    ├── .env.example              # Commit-safe template for the real .env
    ├── templates/                # Jinja2 templates, auto-escaped
    ├── static/style.css
    └── screenshots/              # UI captures used above
```

## Documentation

[`report.md`](report.md) is the full design document: the design assumptions, the Chen-notation ER model, the relational
schema with every constraint justified, the sample-data rationale, all seven queries with their
pgAdmin results, and a walk-through of the request lifecycle and the security measures.
