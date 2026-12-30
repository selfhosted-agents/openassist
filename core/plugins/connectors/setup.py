"""The Google Cloud Console setup card, and the two values it computes, shared by the CLI and the page."""

from __future__ import annotations

from core import version as version_mod
from core.plugins.connectors import clients as clients_mod
from core.clients import hostd as hostd_client

__all__ = ["PAGE_STEP_5", "SETUP", "setup_card"]


#: The redirect URI, computed, never typed: it must match what was registered byte for byte, and the port
#: is overridable. Taken from `hostd_client.base_url()`, the netloc hostd answers on. A page-started flow
#: returns to the console, so the page's card prints `callback_uri` instead.
def _redirect_uri(callback_uri: str = "") -> str:
    return callback_uri or f"{hostd_client.base_url()}/v1/connect/callback"


#: The .env path, printed: the card computes every value the owner types.
def _env_file() -> str:
    return str(version_mod.REPO / ".env")


SETUP = """\
Fifteen minutes in the Google Cloud Console, once — because this build ships no Google
client of its own, so you are the publisher of your own copy. Registering one is
console-only; Google has no API for it. That is a publisher identity, not a permission —
the permission is the Google sign-in screen at the end, and no program may click that.

  1. console.cloud.google.com → new project (any name; it is yours, not Google's).
  2. APIs & Services → Library → enable the Gmail API and the Google Calendar API.
  3. OAuth consent screen → External. Add yourself as the only user.
     PUBLISH IT. Do not leave it in Testing: Testing-mode refresh tokens expire after
     seven days, so the sign-in would stop every week and look like a bug rather than
     like a setting. Published-unverified shows one "unverified app" interstitial and
     then works. `gmail.readonly` and `calendar.readonly` are covered by the personal-use
     exemption, so no CASA security assessment is needed for them.
  4. Credentials → Create → OAuth client ID → Desktop app.

     There is NO redirect-URI field on that screen, and there is not meant to be: a
     Desktop-app client accepts loopback redirects on any port, which is what this
     machine sends —

       {redirect_uri}

     (This card used to say "add this redirect URI exactly" here. There is no box.)

  5. Put the two values in this file, each on its own line:

       {env_file}

       {id_name}=...apps.googleusercontent.com
       {secret_name}=...

     then restart the credential process so the running one actually sees them:

       openassist hostd

     Why .env and not a shell variable: hostd reads this file at start and never sees
     your shell, so a variable exported in one terminal reaches nothing. The .env file is
     the one place the values survive a restart.

     The client secret is NOT a user credential: for an installed application Google's own
     documentation says it is not treated as one, because it ships inside every copy of the
     app. Your refresh token is the secret, and that goes in OpenAssist's own encrypted store,
     held by hostd, never by this process and never anywhere in the clear.

Then: sign in from the Google Workspace connector's page, or `openassist connect google`.
"""


#: Step 5 for a page: the form that hands the values to hostd, not a `.env` and a restart. The other lines are
#: the terminal's (`tests/connectors/test_connect_api.py`).
PAGE_STEP_5 = """\
  5. Copy the client ID and the client secret. On this console open Settings › Security,
     under Connected accounts, press "Connect Google", paste the two values and Save.
     They go straight to the credential process (hostd), which keeps them; no page
     shows them again, and there is no file to edit and nothing to restart.

"""
_STEP_5, _AFTER_5 = "  5. Put the two values", "     The client secret is NOT"
_TERMINAL_TOO = ", or `openassist connect google`"


def setup_card(slug: str = "google", *, callback_uri: str = "", page: bool = False) -> str:
    """The card, rendered at one call site, with the variable names from `clients.recommended` so the card and
    hostd's hint cannot disagree.
    """
    id_name, secret_name = clients_mod.recommended(slug)
    card = SETUP
    if page:
        # A page says no command and no code mark: what is typed on a page is typed into its own fields.
        head, rest = card.split(_STEP_5, 1)
        card = (head + PAGE_STEP_5 + _AFTER_5 + rest.split(_AFTER_5, 1)[1]).replace(_TERMINAL_TOO, "").replace("`", "")
    return card.format(redirect_uri=_redirect_uri(callback_uri), env_file=_env_file(),
                        id_name=id_name, secret_name=secret_name)
