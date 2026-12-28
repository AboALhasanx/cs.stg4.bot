"""Production WSGI entry point for Vercel (Python Flask preset).

Vercel detects Flask from `requirements.txt` and loads the top-level `app`
object from this file. `csbot.webhook.create_app()` builds the Flask app
lazily: settings and the bot engine are only created when a webhook request
arrives, so the health endpoint stays cheap and cold starts do the minimum work.
"""

from csbot.webhook import app  # noqa: F401
