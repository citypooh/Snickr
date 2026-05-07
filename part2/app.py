"""
app.py — Snickr Flask application entry point

Responsibilities:
  1. Create the Flask application instance
  2. Load SECRET_KEY for session cookie signing
  3. Register the four blueprints (auth, workspace, channel, message)
  4. Run the development server

Blueprint responsibilities:
  - auth      : register / login / logout / profile (auth.py)
  - workspace : workspace CRUD, member invitations, admin toggle (workspace.py)
  - channel   : public / private / direct channel creation, join, invite (channel.py)
  - message   : message posting, chronological listing, keyword search (message.py)

Run:
  $ python app.py        # development mode (debug=True)
  Open http://127.0.0.1:5000 in your browser.
"""

import os
from flask import Flask
from dotenv import load_dotenv

from auth import auth as auth_bp
from workspace import workspace as workspace_bp
from channel import channel as channel_bp
from message import message as message_bp


load_dotenv()

app = Flask(__name__)

# Used to sign session cookies. If SECRET_KEY in .env is empty, fall back to a
# development-only key. In production, always set a strong random value in .env.
app.secret_key = os.getenv("SECRET_KEY") or "dev-only-change-me"

app.register_blueprint(auth_bp)
app.register_blueprint(workspace_bp)
app.register_blueprint(channel_bp)
app.register_blueprint(message_bp)

# Note: the root URL ("/") is handled by workspace.list_workspaces.
# When the user is not logged in, the @login_required decorator redirects to /login.


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
