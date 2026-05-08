# Snickr — Final Project Report (Projects 1 & 2)

*A Slack-like collaboration platform built on top of PostgreSQL and Flask.*

**Repository:** <https://github.com/citypooh/Snickr>

---

# 1. Introduction

This report consolidates the deliverables of both projects:

* **Project 1** designs and populates the underlying relational
  database. We define the conceptual model, translate it to a
  PostgreSQL schema with appropriate keys, constraints, and indexes,
  load hand-crafted sample data, and validate the design with seven
  required queries.
* **Project 2** builds a multi-user web application on top of that
  database. The interface is a Python/Flask server that authenticates
  users, enforces workspace/channel membership rules, runs
  parameterised SQL against PostgreSQL, and renders auto-escaped
  Jinja2 templates. The web layer turns the abstract queries of
  Project 1 into navigable pages: *log in → list workspaces → open
  a workspace → open a channel → read & post messages → search across
  authorised content → invite collaborators*.

The remainder of this document is organised as follows. Section 2
lists the design assumptions. Sections 3–5 describe the conceptual
ER model, the relational schema, and the sample data. Section 6
walks through the seven required SQL queries with screenshots from
pgAdmin. Sections 7–9 cover the Project 2 web application: its file
structure and request lifecycle, the security and concurrency
measures, and a session walk-through with screenshots from the
running site. Section 10 lists every file in the repository.

# 2. Design assumptions

The schema and the application were shaped by the following
decisions.

1. **Surrogate integer keys** (`user_id`, `workspace_id`, …) on every
   table, with `UNIQUE` constraints on the natural keys (`email`,
   `username`, workspace name, channel-within-workspace name). This
   lets the natural attributes change without breaking foreign keys,
   and keeps composite joins simple.
2. **Workspace administrators are a role**, not a separate entity:
   a boolean `is_admin` flag on `workspace_members` keeps the schema
   compact and avoids duplicating the membership relation. A
   workspace can have any number of administrators; the creator is
   automatically inserted as the first one.
3. **All channel types share one table** (`channels.type IN
   ('public','private','direct')`). Direct channels use a synthetic
   canonical name such as `dm:alice-carol`, computed from the two
   participants’ usernames sorted alphabetically. Membership is
   handled uniformly through `channel_members`, so listings, search,
   and message retrieval work without per-type special cases.
4. **Invitations are first-class objects** with a `status`
   (`pending` / `accepted` / `declined`) and a time stamp. They
   survive even after the invitee joins or refuses, which is what
   makes Query #4 (“invited > 5 days ago, not joined”) possible and
   what allows the application to render a clear invitation history.
5. **Workspace invitations may target unregistered emails**, so
   `workspace_invitations.invitee_email` is `NOT NULL` while
   `invitee_id` is nullable until the address is linked to an
   account. Channel invitations always reference an existing user.
6. **All actions carry a `TIMESTAMPTZ`** (`created_at`, `joined_at`,
   `invited_at`, `posted_at`). The system can therefore present
   sortable history and answer time-based questions, and the sample
   data uses `NOW() - INTERVAL '...'` so the time-based queries stay
   meaningful regardless of when the script is run.
7. **Access control lives in the application layer.** Per the
   project guidelines we do *not* use database roles, views, or
   row-level security; every query joins through the membership
   tables to filter rows the user is not allowed to see (Query #7
   and the corresponding `/search` route in Project 2).
8. **The web tier is a thin, stateless Flask process** (Project 2).
   It carries no in-process state across requests; the only per-user
   state is the signed session cookie that holds `user_id` and
   `username`. Every request re-derives authorisation from the
   database, so two users browsing simultaneously cannot leak state
   between each other.
9. **Bookmarkable, RESTful URLs.** Each workspace, channel, and
   search result has a stable URL of the form
   `/workspace/<id>`, `/channel/<id>`, `/search?q=...`. Users may
   bookmark and share these URLs; the server re-checks authorisation
   on every request, so a stale or shared link is never a privilege
   escalation.
10. **All SQL is parameterised**, all HTML is auto-escaped, and all
    multi-statement workflows that must be atomic (channel creation
    + first-member insert; workspace creation + admin insert) run
    inside an explicit `BEGIN` / `COMMIT` block. These are the
    measures that satisfy the SQL-injection / XSS / concurrency
    requirements of the specification (see Section 8).

# 3. ER diagram

The conceptual model contains eight entities. The diagram below
keeps the same eight-box layout used in the Project 1 report —
each table is rendered as a labelled box with its column list
inside (PK columns underlined) — and replaces only the lines and
shapes with standard Chen-style notation:

* **Single rectangles** — strong entities (USERS, WORKSPACES,
  WORKSPACE_INVITATIONS, CHANNELS, CHANNEL_INVITATIONS, MESSAGES).
* **Double rectangles** — *weak* entities (WORKSPACE_MEMBERS,
  CHANNEL_MEMBERS), whose primary keys are formed entirely from
  the parents' keys and which cannot exist without a parent row in
  both `users` and the corresponding workspace / channel.
* **Diamonds** between two entities — binary relationships, with
  the cardinality of each side written next to the corresponding
  edge as `1`, `0,1`, `N`, or `M`.
* **Identifying relationships** — the relationships that connect a
  weak entity to its parents (`USERS ⇒ joins ⇒ WORKSPACE_MEMBERS`,
  `WORKSPACES ⇒ has ⇒ WORKSPACE_MEMBERS`, and the same pair for
  channels). They are drawn with thicker diamond and edge strokes
  to approximate the standard Chen "double-diamond" shape, which
  Mermaid cannot render natively.
* **Underlined attributes** — primary-key columns are underlined
  inside each entity box (every box has at least one underlined
  attribute; the two weak entities have two). Foreign-key columns
  are tagged `(FK)` and unique-key columns `(UK)` for reference.

The rendered diagram is shown below.

![Chen-style ER diagram](part1/screenshots/er_diagram_chen.png)

**Notation legend.**

| Symbol                          | Meaning                                       |
|---------------------------------|-----------------------------------------------|
| Single rectangle                | Strong entity                                 |
| Double rectangle                | Weak entity (existence-dependent)             |
| Diamond                         | Relationship                                  |
| Double diamond *(thick stroke)* | Identifying relationship for a weak entity    |
| Underlined attribute            | Primary-key column                            |
| `(FK)` / `(UK)` tag             | Foreign-key / unique-key column               |
| `1` / `0,1` / `N` / `M` on edge | Cardinality on the entity side                |

**Relationships at a glance.**

| #  | Relationship                                            | Cardinality |
|----|---------------------------------------------------------|-------------|
| 1  | USERS — *creates* — WORKSPACES                          | 1 : N       |
| 2  | USERS ⇒ *joins* ⇒ WORKSPACE_MEMBERS *(identifying)*     | 1 : N       |
| 3  | WORKSPACES ⇒ *has* ⇒ WORKSPACE_MEMBERS *(identifying)*  | 1 : N       |
| 4  | USERS — *sends* — WORKSPACE_INVITATIONS                 | 1 : N       |
| 5  | USERS — *receives* — WORKSPACE_INVITATIONS              | 0,1 : N     |
| 6  | WORKSPACES — *for* — WORKSPACE_INVITATIONS              | 1 : N       |
| 7  | WORKSPACES — *contains* — CHANNELS                      | 1 : N       |
| 8  | USERS — *creates* — CHANNELS                            | 1 : N       |
| 9  | USERS ⇒ *joins* ⇒ CHANNEL_MEMBERS *(identifying)*       | 1 : N       |
| 10 | CHANNELS ⇒ *has* ⇒ CHANNEL_MEMBERS *(identifying)*      | 1 : N       |
| 11 | USERS — *sends* — CHANNEL_INVITATIONS                   | 1 : N       |
| 12 | USERS — *receives* — CHANNEL_INVITATIONS                | 1 : N       |
| 13 | CHANNELS — *for* — CHANNEL_INVITATIONS                  | 1 : N       |
| 14 | CHANNELS — *contains* — MESSAGES                        | 1 : N       |
| 15 | USERS — *posts* — MESSAGES                              | 1 : N       |

A *user* therefore plays five distinct roles relative to the rest
of the model — creator (workspaces, channels), member, inviter
(`sends`), invitee (`receives`), and message author — all of which
are modelled as foreign keys from the corresponding tables back to
`users(user_id)`. The deletion policies are chosen accordingly to
preserve audit information (see Section 4). Note that
`receives WORKSPACE_INVITATIONS` has the `0,1 : N` cardinality
because `workspace_invitations.invitee_id` may be NULL — workspace
invitations may target unregistered email addresses, in which case
no `users` row exists yet.

# 4. Relational schema

Full DDL is in `part1/sql/01_schema.sql`. Eight tables plus five
explicit indexes; everything is created by one transactional script
that drops the tables in reverse-dependency order so the loader is
idempotent.

| Table                   | Primary key                          | Notable constraints |
|-------------------------|--------------------------------------|---------------------|
| `users`                 | `user_id` (SERIAL)                   | UNIQUE on `email`, `username`; CHECK on email format |
| `workspaces`            | `workspace_id` (SERIAL)              | UNIQUE on `name`; FK `created_by → users` |
| `workspace_members`     | (`workspace_id`,`user_id`)           | `is_admin` flag; CASCADE on both FKs |
| `workspace_invitations` | `invitation_id` (SERIAL)             | `status` CHECK; UNIQUE(`workspace_id`,`invitee_email`,`status`) |
| `channels`              | `channel_id` (SERIAL)                | `type` CHECK; UNIQUE(`workspace_id`,`name`) |
| `channel_members`       | (`channel_id`,`user_id`)             | CASCADE on both FKs |
| `channel_invitations`   | `invitation_id` (SERIAL)             | `status` CHECK; UNIQUE(`channel_id`,`invitee_id`,`status`) |
| `messages`              | `message_id` (BIGSERIAL)             | `body` non-empty CHECK; index on (`channel_id`,`posted_at`) |

**Key constraint choices.**

* **`ON DELETE CASCADE`** on every dependent membership / message
  table so removing a workspace, channel or user automatically
  cleans up the orphans (memberships, channel rows, message rows
  that belong only to that container).
* **`ON DELETE RESTRICT`** on `messages.sender_id`,
  `workspaces.created_by`, `channels.created_by` so historical
  authorship cannot vanish silently — deleting a user who has ever
  posted or created anything fails loudly and forces an explicit
  decision.
* **`ON DELETE SET NULL`** on `workspace_invitations.invitee_id`:
  if the invitee deletes their account the invitation row is kept
  for audit purposes but the FK is cleared. The `invitee_email`
  column still records who was originally invited.
* **UNIQUE on invitations** prevents duplicate active invites for
  the same recipient — the application can re-send an invitation
  only after the previous one has been accepted or declined.

**Indexes.** Beyond the implicit indexes that come with primary
keys and `UNIQUE` constraints, the schema declares five explicit
indexes:

| Index                          | Purpose                                           |
|--------------------------------|---------------------------------------------------|
| `wm_user_idx (user_id)`        | "Workspaces this user belongs to" lookups         |
| `cm_user_idx (user_id)`        | "Channels this user belongs to" lookups           |
| `channels_workspace_idx`       | List channels of a workspace (used on every page) |
| `messages_channel_time_idx`    | Composite (`channel_id`,`posted_at`) for chronological message lists |
| `messages_sender_idx`          | "Messages I have ever posted" (Query 6 / search)  |

After running `01_schema.sql` in pgAdmin the *Messages* panel
confirms a clean load:

![Schema loaded](part1/screenshots/schema_loaded.png)

# 5. Sample data

Hand-crafted to exercise every required query without inflation:
**6 users, 2 workspaces, 7 channels, 3 workspace invitations,
5 channel invitations, 15 messages.** The full script is in
`part1/sql/02_sample_data.sql`.

```text
USERS                                 WORKSPACES
alice  – admin of W1, member of W2    W1: NYU Faculty
bob    – admin of W1                  W2: Coop Board
carol  – member of W1
david  – member of W1
eve    – admin of W2
frank  – signed up but no workspaces

W1 channels:                          W2 channels:
  #general          public            #general   public  – eve, alice
  #grad-admissions  public            #budget    public  – eve  (alice NOT in)
  #undergrad-edu    public
  #hiring           private
  dm:alice-carol    direct
```

![Sample data overview](part1/screenshots/sample_data.png)

The data was designed so that the following corner cases all show up
at once:

* The keyword `perpendicular` appears in **5** messages spread
  across public, private, and the `#budget` channel that alice
  cannot see — Query #7 must include and exclude the right rows
  simultaneously.
* `#grad-admissions` has both an *accepted* (carol, 9 d) and a
  *pending* (david, 7 d) invitation; only the latter must be counted
  by Query #4.
* `#undergrad-edu` has an *old* pending (david, 6 d — counted) and a
  *recent* pending (carol, 3 d — **not** counted), proving the
  5-day threshold is enforced.
* Workspace invitations include both an existing user (eve) and an
  unregistered email (`frank@coop.com`), exercising the
  `invitee_id` / `invitee_email` design from Section 2.5.
* `frank` has no memberships at all, which is critical for Query #2:
  when frank tries to create a channel, the authorisation check must
  silently insert zero rows.

**Passwords for the sample accounts.** For Project 2 the
`password_hash` column stores the SHA-256 hexdigest of the
plaintext password. To make the documented sample accounts
actually log in, every account uses its username as its password
(e.g. `alice` / `alice`, `bob` / `bob`, …, `frank` / `frank`).
This convention is documented in `README.md`.

After loading, the script commits cleanly:

![Sample data loaded](part1/screenshots/sample_data_loaded.png)

# 6. Required SQL queries and results

The seven queries are taken verbatim from `part1/sql/03_queries.sql`
(placeholder version). The screenshots come from running the
fully-substituted version in `part1/sql/04_test_queries.sql` inside
pgAdmin 4 against the sample data of Section 5.

## 6.1 Query 1 — Create a user account

```sql
INSERT INTO users (email, username, nickname, password_hash)
VALUES (:'email', :'username', :'nickname', :'password_hash')
RETURNING user_id, email, username, nickname, created_at;
```

Test: created `grace@nyu.edu`. The `UNIQUE` constraints on `email`
and `username` reject any duplicate re-run, and the email `CHECK`
constraint rejects malformed addresses before the row is even
considered for insertion.

![Q1 result](part1/screenshots/q1_create_user.png)

## 6.2 Query 2 — Create a public channel (with authorisation)

```sql
BEGIN;
WITH new_channel AS (
    INSERT INTO channels (workspace_id, name, type, created_by)
    SELECT :workspace_id, :'channel_name', 'public', :user_id
    WHERE EXISTS (
        SELECT 1 FROM workspace_members
        WHERE workspace_id = :workspace_id
          AND user_id      = :user_id
    )
    RETURNING channel_id, workspace_id, name, type, created_by, created_at
)
INSERT INTO channel_members (channel_id, user_id)
SELECT channel_id, :user_id FROM new_channel;
COMMIT;
```

The `WHERE EXISTS` inside the `INSERT … SELECT` performs the
authorisation check **atomically**: if the caller is not a workspace
member the CTE returns zero rows, so the second `INSERT` also
inserts nothing. The whole pair runs inside one transaction, so a
crash between the channel insert and the membership insert can never
leave a "channel with no members" behind. This is exactly the
pattern the application code in `part2/channel.py` uses.

**Test 2a** — alice (member of NYU Faculty) creates `#random` →
one channel + one membership row inserted.

![Q2a authorised](part1/screenshots/q2_create_channel_ok.png)

**Test 2b** — frank (NOT a member) tries to create `#spam` → zero
rows inserted; the verifying `SELECT count(*) … name='spam'` confirms.

![Q2b denied](part1/screenshots/q2_create_channel_denied.png)

## 6.3 Query 3 — Workspace administrators

```sql
SELECT  w.workspace_id, w.name AS workspace_name,
        u.user_id  AS admin_user_id,
        u.username AS admin_username,
        u.nickname AS admin_nickname
FROM    workspaces        w
JOIN    workspace_members wm ON wm.workspace_id = w.workspace_id
JOIN    users             u  ON u.user_id       = wm.user_id
WHERE   wm.is_admin = TRUE
ORDER BY w.workspace_id, u.username;
```

NYU Faculty has two admins (alice, bob), Coop Board has one (eve).

![Q3 result](part1/screenshots/q3_admins.png)

## 6.4 Query 4 — Pending channel invites older than 5 days

```sql
SELECT  c.channel_id, c.name AS channel_name,
        COUNT(*) FILTER (
            WHERE ci.invitation_id IS NOT NULL
              AND ci.invited_at < NOW() - INTERVAL '5 days'
              AND NOT EXISTS (
                    SELECT 1 FROM channel_members cm
                    WHERE cm.channel_id = c.channel_id
                      AND cm.user_id    = ci.invitee_id
              )
        ) AS pending_invites_older_than_5_days
FROM    channels c
LEFT JOIN channel_invitations ci ON ci.channel_id = c.channel_id
WHERE   c.workspace_id = :workspace_id
  AND   c.type         = 'public'
GROUP BY c.channel_id, c.name
ORDER BY c.name;
```

The `LEFT JOIN` keeps channels with zero invitations (so they appear
with a count of 0). The `COUNT(*) FILTER (...)` aggregate then
counts only invitations that are old enough *and* whose invitee has
not joined yet. The three filter conditions correspond directly to
the three things the requirement asks about.

For `NYU Faculty`: `general` 0, `grad-admissions` 1 (david, 7 d),
`random` 0, `undergrad-edu` 1 (david, 6 d). The carol invitation
to `undergrad-edu` is correctly excluded because it is only 3 days
old, and the carol invitation to `grad-admissions` is excluded
because it has already been *accepted* (carol now appears in
`channel_members`).

![Q4 result](part1/screenshots/q4_pending_invites.png)

## 6.5 Query 5 — All messages in a channel

```sql
SELECT  m.message_id, m.posted_at,
        u.username AS sender_username, u.nickname AS sender_nickname,
        m.body
FROM    messages m
JOIN    users    u ON u.user_id = m.sender_id
WHERE   m.channel_id = :channel_id
ORDER BY m.posted_at ASC, m.message_id ASC;
```

For `#grad-admissions` in NYU Faculty — two posts, in chronological
order. The composite index `messages_channel_time_idx
(channel_id, posted_at)` makes this lookup an index-range scan
instead of a sort over the whole table.

![Q5 result](part1/screenshots/q5_channel_messages.png)

## 6.6 Query 6 — All messages by a user

```sql
SELECT  m.message_id, m.posted_at,
        w.name AS workspace_name,
        c.name AS channel_name, c.type AS channel_type,
        m.body
FROM    messages   m
JOIN    channels   c ON c.channel_id   = m.channel_id
JOIN    workspaces w ON w.workspace_id = c.workspace_id
WHERE   m.sender_id = :user_id
ORDER BY m.posted_at ASC, m.message_id ASC;
```

For alice — six rows covering every channel type (public, private,
direct) across both workspaces.

![Q6 result](part1/screenshots/q6_user_messages.png)

## 6.7 Query 7 — Keyword search with access control

```sql
SELECT  m.message_id, m.posted_at,
        w.name AS workspace_name,
        c.name AS channel_name, c.type AS channel_type,
        sender.username, m.body
FROM    messages   m
JOIN    channels   c       ON c.channel_id   = m.channel_id
JOIN    workspaces w       ON w.workspace_id = c.workspace_id
JOIN    users      sender  ON sender.user_id = m.sender_id
WHERE   m.body ILIKE '%perpendicular%'
  AND   EXISTS (SELECT 1 FROM channel_members cm
                WHERE cm.channel_id = c.channel_id
                  AND cm.user_id    = :user_id)
  AND   EXISTS (SELECT 1 FROM workspace_members wm
                WHERE wm.workspace_id = w.workspace_id
                  AND wm.user_id      = :user_id);
```

The two `EXISTS` clauses encode the access rule from the
specification exactly: the caller must be a member of *both* the
channel and its parent workspace. `ILIKE` makes the keyword search
case-insensitive. This is the exact query that backs the `/search`
route in Project 2 (see Section 7.4); the only difference is that
the application wraps it in a `LIMIT` and supplies the keyword from
the URL’s `q=` parameter.

**For alice** — four hits. eve's `#budget` message is correctly
hidden because alice is not a member of that channel.

![Q7 alice](part1/screenshots/q7_alice.png)

**For eve** — two hits (her own `#budget` post and alice's
`Coop Board #general` post). All NYU Faculty perpendicular
messages disappear because eve is not in NYU Faculty.

![Q7 eve](part1/screenshots/q7_eve.png)

These two results, taken side by side, prove that application-level
access control is correctly enforced **by the query alone**, without
any view or DBMS-side privilege.

# 7. Web application architecture

Project 2 is a small Python/Flask web app built directly on the
Project 1 schema. We deliberately kept it small — the goal was to
keep most of the data and access-control logic visible as plain
SQL.

## 7.1 Repository layout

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

## 7.2 The request lifecycle

Take a typical authenticated request, such as "open `#general` in
NYU Faculty". The path through the application looks like this:

1. The browser sends `GET /channel/1` together with the user's
   signed session cookie.
2. Flask routes the request to `channel_detail` in
   `part2/channel.py`. The `@login_required` decorator first
   checks `session["user_id"]`; if the cookie is missing, expired,
   or tampered with, Flask leaves `session` empty and the
   decorator sends the user to `/login`.
3. The view opens a connection through `db.get_conn()` and runs
   two parameterised queries: one to confirm the caller is a
   member of the channel (and, through it, of the workspace), and
   a second to load the actual message list (Query 5 from §6.5).
4. If the membership check fails, the view returns a 403.
   Otherwise it hands the messages off to
   `templates/channel_detail.html`, which extends
   `templates/base.html`. Jinja2's auto-escaping turns every
   `{{ message.body }}` and `{{ user.nickname }}` into safe HTML.
5. Flask sends the response back. The session cookie is not
   rotated, and the only server-side state is the single
   `psycopg2` connection — which is closed before the response
   leaves.

Nothing about this flow keeps state inside the Flask process.
Two users hitting the server at the same time share nothing except
the database itself, so concurrency control falls naturally onto
PostgreSQL (see §8.4).

## 7.3 File-by-file responsibilities

**`part2/app.py`** — the entry point. It loads `.env` via
`python-dotenv`, sets `app.secret_key` from `SECRET_KEY`, and
registers the four blueprints (`auth`, `workspace`, `channel`,
`message`). Running `python app.py` from `part2/` starts the
development server on `127.0.0.1:5000`.

**`part2/db.py`** — a single-purpose module that exposes
`get_conn()`, a thin wrapper around `psycopg2.connect(...)` that
reads its parameters (`DB_HOST`, `DB_NAME`, `DB_USER`,
`DB_PASSWORD`) from environment variables. Every blueprint calls
`db.get_conn()` rather than connecting directly, so credentials
never leak into the Python source.

**`part2/utils.py`** — small utilities. For now this is just the
`@login_required` decorator, which bails out of any view that the
caller is not signed into. Flask sessions are *signed* with
`SECRET_KEY`, not encrypted, which means the cookie is readable
but cannot be modified without breaking the signature. The
decorator therefore trusts the signature, not the secrecy of the
cookie.

**`part2/auth.py`** — `/register`, `/login`, `/logout`, `/profile`.
Passwords are hashed with SHA-256 on the way in
(`hashlib.sha256(...)`) and compared with the stored hash on the
way out. The login route runs Query 1's lookup using a
parameterised statement; on success it stores `user_id` and
`username` in `session` and redirects to `/`. The logout route
simply clears the session.

**`part2/workspace.py`** — workspace listing, detail, creation,
member listing, invitation. The detail view shows the workspace's
channels filtered by the caller's membership: public channels are
visible to every workspace member; private channels and DMs only
appear if the caller is in `channel_members`. The creation route
runs the two-step "create workspace then insert creator as admin"
pattern in a single transaction, exactly mirroring Query 2's CTE
shape but for workspaces.

**`part2/channel.py`** — channel detail (read messages),
creation (public, private, or direct), join, and channel-level
invitation. `create()` reuses the Query 2 CTE pattern almost
verbatim. `create_direct()` computes a canonical name like
`dm:alice-carol` from the two participants' usernames sorted
alphabetically, so the same two people can't end up with two
different DM channels with each other.

**`part2/message.py`** — message posting and the `/search` route.
The `post` view inserts a row into `messages` after verifying
channel membership; the `search` view runs Query 7 with the keyword
substituted in via `psycopg2`'s `%s` parameter, so the user-supplied
text never touches the SQL string directly.

**`part2/templates/`** — Jinja2 layouts. `base.html` defines the
shell (top bar, flash-message area, content block); the other
templates extend it. Auto-escaping is on by default, so any value
that the user has stored in the database — message bodies,
nicknames, channel names — is HTML-escaped automatically when it
is rendered. **No template ever uses `{{ ... | safe }}`** on
user-supplied data.

**`part2/static/style.css`** — minimal styling (a navbar, a
sidebar layout, a list-of-messages style). Static files are served
directly by Flask in development.

## 7.4 The seven queries inside the application

The Project 2 routes implement the Project 1 queries fairly
directly, one route per query in most cases:

| Query | Implemented as                                                      |
|-------|---------------------------------------------------------------------|
| Q1    | `auth.register` — `INSERT INTO users ... RETURNING user_id`         |
| Q2    | `channel.create` — CTE-based atomic channel + membership insert     |
| Q3    | `workspace.detail` (admin badge) — joins `workspace_members.is_admin` |
| Q4    | `workspace.detail` (pending-invites column) — `COUNT FILTER` aggregate |
| Q5    | `channel.detail` — chronological messages joined with sender info   |
| Q6    | `auth.profile` — all messages by the logged-in user                 |
| Q7    | `message.search` — `ILIKE` + double `EXISTS` membership check       |

`/search` is worth singling out because it is the clearest
demonstration of how access control works in this app. Two users
typing the *same* keyword see *different* results — the two
`EXISTS` clauses re-derive each user's authorisation from the
membership tables on every request, so there is no in-memory
notion of "what alice can see" that could go stale.

# 8. Security and concurrency

The specification calls for explicit measures against SQL
injection and cross-site scripting, an explicit story about
session state and bookmarkable URLs, and an explicit story about
transactions / concurrency. Below is how Snickr addresses each.

## 8.1 SQL injection

Every query in `part2/*.py` is run through `psycopg2`'s
parameterised API:

```python
cur.execute(
    "SELECT user_id, password_hash FROM users WHERE username = %s",
    (username,),
)
```

The `%s` placeholders are not string interpolation: psycopg2
sends the SQL text and the bind values to PostgreSQL separately,
and the driver also enforces type checks. So a payload like
`'; DROP TABLE users; --` ends up matching against a row with
that literal username (and finding none) instead of running as a
second statement. We never build SQL from user input with
`%`-formatting, `+`-concatenation, or f-strings. The only piece
of SQL that involves user-typed text at all is the search keyword
in `message.search()`, and that too is passed as a `%s`
parameter.

## 8.2 Cross-site scripting (XSS)

All HTML is rendered through Jinja2, which auto-escapes every
`{{ expression }}` by default. In practice this means that a
message body like `<script>alert(1)</script>` is rendered into the
page source as
`&lt;script&gt;alert(1)&lt;/script&gt;` — the browser shows it as
text instead of running it. The `| safe` filter is never applied
to user data, and there is no `Markup(...)` construction of HTML
from user strings anywhere in the Python code.

Every response goes out as `text/html; charset=utf-8` (Flask's
default) and the templates declare `<meta charset="utf-8">`
explicitly, so character-set confusion tricks like UTF-7 XSS don't
apply here.

## 8.3 Sessions and bookmarkable URLs

Snickr uses Flask's signed-cookie session: when the user logs in,
the server stores `user_id` and `username` in `flask.session`,
which Flask serialises into a cookie signed with `app.secret_key`.
Subsequent requests carry the cookie; Flask verifies the signature
and re-populates `session`. If the cookie is tampered with the
signature check fails and `session` is empty, which the
`@login_required` decorator catches as "not logged in".

`SECRET_KEY` therefore touches every authenticated route
indirectly. It is loaded from `.env` (which is `.gitignore`d) so
that production keys never appear in source control. In
development we use a placeholder value documented in
`.env.example`; in production it is meant to be replaced with
`python -c "import secrets; print(secrets.token_hex(32))"`.

URLs are deliberately RESTful and bookmarkable:

| URL                        | Meaning                                  |
|----------------------------|------------------------------------------|
| `/`                        | Workspace list for the logged-in user    |
| `/workspace/<id>`          | One workspace's channels & invitations   |
| `/channel/<id>`            | Read & post messages                     |
| `/search?q=keyword`        | Keyword search results                   |
| `/workspace/<id>/invite`   | Send a workspace invitation              |

A bookmarked `/channel/42` works the next day if and only if the
user is still a member of channel 42; otherwise the membership
check inside the view returns 403. The same is true for sharing a
search URL with another user — the shared URL re-runs Query 7 with
the *receiver's* `user_id`, so each viewer sees only what *they*
are authorised to see. Sharing a URL never grants extra access.

## 8.4 Transactions and concurrency

Two scenarios in the application require atomicity beyond a
single `INSERT`:

1. **Workspace creation**: insert into `workspaces` and then
   insert the creator into `workspace_members` with
   `is_admin=TRUE`.
2. **Channel creation**: insert into `channels` (only if the
   caller is a workspace member) and then insert the creator into
   `channel_members`.

Both are implemented as a single SQL statement built around a
Common Table Expression (the Query 2 pattern). PostgreSQL runs
that statement inside one implicit transaction; either both rows
land, or neither does. We additionally wrap the application code
in an explicit `BEGIN` / `COMMIT` (`channel.py`,
`workspace.py`) so that if the second `INSERT` fails for any
reason (e.g. a unique-constraint clash) the first one is rolled
back as well. The result is that there is never a "channel with
no members" state visible to another concurrent reader.

Because PostgreSQL uses MVCC, two users reading the same channel
concurrently never block each other. Two users posting messages
concurrently each take a row-level lock on the new row in
`messages`, but no shared lock on the channel — so the only
serialisation point is the autoincrement of `message_id`, which is
managed by the `BIGSERIAL` sequence and is contention-free in
practice.

## 8.5 Authorisation re-checked on every request

One design decision we stuck to throughout: authorisation results
are never cached in memory. Every page load, every search, every
"post message" hits the membership tables again. The practical
consequences are:

* If an admin kicks a user out of a workspace, the user's open tab
  loses access on its very next page load — there is no stale
  cookie that can keep them signed in.
* A bookmarked channel URL is safe to share. If the recipient is
  not in the channel, they get a 403, not a leak.
* The web tier can be scaled horizontally (multiple Flask
  processes behind a load balancer) without any session-affinity
  tricks, because the only shared state lives in PostgreSQL.

# 9. Sample sessions (Project 2 walk-through)

The screenshots below were captured while logged in as `alice` and,
for the search example, as different users in different tabs. They
illustrate the request flow described in Section 7.2 end-to-end.

## 9.1 Logging in

![Login page](part2/screenshots/1_Login_page.png)

The login page (`/login`) is the only public entry point besides
`/register`. The form posts `username` and `password` to
`auth.login`, which hashes the password with SHA-256 and looks up
the user via a parameterised query. On success, the route stores
`user_id` and `username` in `session` and redirects to `/`. On
failure it just shows a generic flash message above the form;
notably, the message doesn't tell you which of the two fields was
wrong, so the response can't be used to enumerate usernames.

## 9.2 Workspace list

![Workspace list](part2/screenshots/2_Workspace_list.png)

After login the user lands on `/`, handled by
`workspace.list_workspaces`. The view runs a single query that
joins `workspace_members` with `workspaces` and returns only the
workspaces the caller actually belongs to. Alice is in both
`NYU Faculty` and `Coop Board`, so her list shows two cards.
Frank, who has no memberships at all, would get an empty list and
a prompt to create one. The "Create new workspace" form at the
top of the page posts to `workspace.create`, which runs the
"create + admin insert" transaction from §8.4.

## 9.3 Workspace detail

![Workspace detail](part2/screenshots/3_workspace_detail.png)

Clicking a workspace opens `/workspace/<id>` (`workspace.detail`).
The page shows three blocks:

* **Channels visible to me** — public channels of this workspace
  *plus* the private/direct channels I am explicitly a member of.
  This is the application-side enforcement of the channel-type
  visibility rule.
* **Members** — `workspace_members` joined with `users`, with a
  small "admin" badge when `is_admin = TRUE` (Query 3).
* **Pending invites older than 5 days** — the
  `COUNT(*) FILTER (...)` aggregate from Query 4, displayed per
  channel so an admin can see at a glance which invitations have
  gone stale.

The "Create channel" and "Invite member" controls are gated on the
caller's role (member or admin) by inspecting the same membership
rows the page already loaded — there is no second round-trip to
"check if I'm allowed to see the form".

## 9.4 Channel messages

![Channel messages](part2/screenshots/4_Channel_messages.png)

Inside a channel (`/channel/<id>`, `channel.detail`) the page
shows the message list (Query 5), oldest-first, joined with the
sender's nickname. Even when a channel grows to tens of thousands
of messages, the composite index on `(channel_id, posted_at)`
keeps this lookup quick.

Below the message list there is a small `<form>` that posts a new
message to `message.post`. The handler:

1. Re-checks `channel_members` for the caller — a stale `id` in
   the URL can't slip past authorisation this way.
2. Runs `INSERT INTO messages (channel_id, sender_id, body)
   VALUES (%s, %s, %s)` with the form's `body` bound as a
   parameter (no string concatenation involved).
3. Returns a `303 See Other` back to `/channel/<id>`, so a
   browser refresh doesn't re-submit the form.

Because Jinja2 auto-escapes `{{ m.body }}`, a message like
`<img src=x onerror=alert(1)>` ends up as inert text in the page
source rather than running.

## 9.5 Search across authorised content

![Search results](part2/screenshots/5_Search_results.png)

`/search?q=perpendicular` runs Query 7 with the keyword passed in
as a parameter. The result set is per-user, because the two
`EXISTS` clauses re-derive authorisation from `channel_members`
and `workspace_members` on each request. In the screenshot, alice
gets four hits; if eve logs in and opens the same URL, she gets
only two — her own `#budget` post (which alice can't see) plus
the one in `Coop Board #general`.

The URL is fully bookmarkable: `q` is a normal query-string
parameter rather than a hidden form field, so the link can be
saved or shared. And because the membership check happens
*inside* the SQL query, the shared URL is safe — a recipient who
isn't in the right channels just gets an empty result set,
never extra access.

## 9.6 Inviting collaborators

![Workspace invite](part2/screenshots/6_Workspace_invite.png)

The invitation form (`/workspace/<id>/invite`,
`workspace.invite_member`) only renders for workspace admins, and
the POST handler re-checks `is_admin` on the server. The form
accepts an email address — which may or may not belong to an
existing user — and inserts a row into `workspace_invitations`
with `status='pending'`. If the email matches a registered user
the `invitee_id` gets filled in; otherwise it stays `NULL` and we
only keep the `invitee_email`. This is the same shape as the
"`SET NULL`-on-account-deletion" design from §4.

The `UNIQUE(workspace_id, invitee_email, status='pending')`
constraint stops an admin from accidentally clicking *Invite*
twice and creating two pending rows for the same person. If the
previous invitation was already declined, a new pending one is
fine, because `status` is part of the unique key.

# 10. File index

| File                                | Purpose                                                |
|-------------------------------------|--------------------------------------------------------|
| `README.md`                         | Setup, sample accounts, and quick start                |
| `report.md`                         | This document                                          |
| `part1/sql/01_schema.sql`           | DDL: 8 tables, 5 indexes, all constraints              |
| `part1/sql/02_sample_data.sql`      | Hand-crafted test data (with SHA-256 password hashes)  |
| `part1/sql/03_queries.sql`          | The 7 required queries, with placeholders              |
| `part1/sql/04_test_queries.sql`     | The same queries with concrete values, for screenshots |
| `part1/report/`                     | Original Project 1 report and PDF                      |
| `part1/screenshots/`                | pgAdmin screenshots and the Chen-style ER diagram (§6, §3) |
| `part2/app.py`                      | Flask entry point, blueprint registration              |
| `part2/db.py`                       | psycopg2 connection factory                            |
| `part2/auth.py`                     | `/register`, `/login`, `/logout`, `/profile`           |
| `part2/workspace.py`                | Workspace list / detail / create / invite              |
| `part2/channel.py`                  | Channel detail / create (public, private, direct)      |
| `part2/message.py`                  | Message post and `/search`                             |
| `part2/utils.py`                    | `@login_required` decorator                            |
| `part2/templates/`                  | Jinja2 templates (auto-escaped)                        |
| `part2/static/style.css`            | Stylesheet                                             |
| `part2/requirements.txt`            | Flask, psycopg2-binary, python-dotenv                  |
| `part2/screenshots/`                | All web-app screenshots embedded in §9                 |
| `.env.example`                      | Template for environment variables                     |
| `.gitignore`                        | Excludes `.env`, `.venv/`, `__pycache__/`              |
