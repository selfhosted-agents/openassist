"""Mission control — the shell. Everything else is built from `frontend/` (ADR-006).

DESIGN.md's UI section says: reuse mature OSS first, then build **one** custom surface, and the one worth
building is *"the tree of runs with cost/model per node, the approvals queue, and the
efficiency multiplier"* — the thing no vendor UI can give you because none of them own
your event stream. This is that surface.

**Still served by the existing FastAPI process, and still no runtime dependency on Node.**
ADR-002 chose no build step at all and named the condition for revisiting that: a real
limit. Three arrived together — the owner's "3/10" verdict, charts and a flow view that
cannot be hand-written economically, and ~60 lint pins existing to enforce by grep what a
framework enforces by construction. So there is a build step now, and the trade it was
avoiding is avoided differently: **the image's node stage builds the bundle**, so the running
stack has no `npm` anywhere in its path.

This module owns the served surface of mission control: the static directory, the
`StaticFiles` app that serves it, the shell that loads the bundle and carries no
credential (6.2), the sign-in page shown to a browser that has not signed in, the signed
cookie that opens the product, and the two predicates the suite uses to tell one page from
the other. It said "three things and nothing else" for a while after it was five; the
honest list is above and `__all__` is the enforcement. `tokens.css`
is untouched and remains the single source of colour, type, space and motion — Tailwind
reads it through `@theme inline` at runtime rather than baking a second copy.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
import time
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit

from core import datadir
from core.util import stack
from core.views.surfaces.chrome import THEME_JS, THEME_SCRIPT, Chrome, stamp
from fastapi.staticfiles import StaticFiles

__all__ = ["page", "sign_in_page", "safe_next", "sign_in_next", "walked_the_sign_in_page", "served_the_shell",
           "SIGN_IN_MARKER", "SETUP_MARKER", "SAID", "BOOT_ID", "SCRIPT_HASHES", "CONTENT_SECURITY_POLICY", "SECURITY_HEADERS",
           "mint_session", "session_is_valid", "SESSION_COOKIE",
           "session_cookie_name", "SESSION_MAX_AGE_S",
           "static_dir", "static_files", "CACHE_CONTROL", "STATIC"]

# Checkout-anchored, not `__file__`-relative: this module lives in `core/views/surfaces/` since
# WS-0 Stage 3, while the assets stayed at `core/ui/static` — the directory the release
# gate, CI and pyproject all pin (decision 1). `__file__.parent / "ui" / "static"` was
# right only while the module sat flat beside the asset directory; `core/version.py`'s
# `UI_STATIC` pins this exact path off the same root.
STATIC = datadir.checkout_root() / "core" / "ui" / "static"


#: Every asset under `/app/static` is served must-revalidate.
#:
#: THE BUG. `/app/static/dist/app.js` was a bare URL and Starlette's `StaticFiles` sends no
#: `Cache-Control` at all, so browsers fall back to *heuristic freshness* — a fraction of
#: the file's age — and answer from cache without asking the server anything. A user
#: who upgraded to a release that shipped a new control and reopened a tab they always keep
#: open did not see it. Every server-side check passed: the checkout had the source,
#: the committed bundle contained the control, `curl` returned the right bytes, and
#: a FRESH browser context rendered it correctly. The stale copy existed only in the
#: browser, which is why no gate could have caught it.
#:
#: WHY NOT `?v=<hash>`, WHICH WAS TRIED FIRST AND IS THE OBVIOUS ANSWER. The bundle is
#: code-split: `app.js` lazily imports `Admin.js`, `Chart.js`, `Flow.js` and friends, and
#: Vite emits those as imports relative to the *importing module's* URL. Stamping only the
#: document's `<script src>` therefore creates TWO module identities for the same file —
#: `app.js?v=abc` loaded by the page, and `app.js` loaded by every lazy chunk — so React
#: Router was instantiated twice and every view logged "useLocation() may be used only in
#: the context of a <Router> component". The UI suite caught it immediately. Making the
#: query work would mean teaching Vite to stamp every internal import too; making the
#: header work costs one line and cannot have that failure mode, because it never changes
#: a URL.
#:
#: THE COST, stated so nobody "optimises" it away later: one conditional request per asset
#: per page load. `StaticFiles` already sends `ETag` and honours `If-None-Match`, so the
#: answer is a 304 with no body, on loopback, for a single user. That is the correct trade
#: for a surface whose whole job is to show the truth about this machine.
CACHE_CONTROL = "no-cache"


def static_dir() -> Path:
    """Where the UI's assets live. One place, so the mount and the lint agree."""
    return STATIC


def static_files():
    """The mount for `/app/static`, built here so `core/api/door.py` needs a single line.

    Imported lazily: `core.views.surfaces.ui` is imported by CLI paths that never serve HTTP, and making
    them pay for Starlette's staticfiles module (and its `anyio` import) is a cost with no
    return.
    """

    class Revalidating(StaticFiles):
        """`StaticFiles`, plus the one header it does not send. See `CACHE_CONTROL`."""

        def file_response(self, *args, **kwargs):
            response = super().file_response(*args, **kwargs)
            response.headers["cache-control"] = CACHE_CONTROL
            return response

    return Revalidating(directory=str(STATIC))


#: Base name of the cookie that says "this browser has already proved the token once".
#: Never set directly — `session_cookie_name` adds the instance, and the reason is below.
SESSION_COOKIE = "openassist_session"


def session_cookie_name(port: int | str | None) -> str:
    """The cookie name for the instance on `port`.

    PER INSTANCE, because cookies are scoped by HOST and never by port, and this machine
    supervises dev and prod side by side on one host. Under a single shared name, signing in to
    one instance silently overwrites the other's cookie: the neighbour's HMAC is keyed on a
    different token, so it fails verification and the only symptom is the sign-in page
    quietly reappearing in a tab that was working a minute ago. Nothing errors, and nothing
    in a log says why.

    The port is the discriminator both ends already hold without a lookup — the server
    reads it off the request, and a browser walker reads it out of the base URL it was
    pointed at. An unknown port keeps the bare name so the fallback is a working cookie
    rather than an absent one.
    """
    return f"{SESSION_COOKIE}_{port}" if port else SESSION_COOKIE

#: Seven days, SIGNED INTO the cookie and enforced on the server.
#:
#: It was thirty, on the reasoning that rotation could always take it back and the length
#: therefore cost nothing. That reasoning was wrong twice. `Max-Age` is a hint to the
#: browser, so an unsigned expiry is not enforced at all — a copied cookie stayed valid
#: until the token rotated, which on this product is approximately never. And the cookie
#: is NOT the lower-privilege credential it was first described as: `require_token` takes
#: it wherever it takes the bearer, so it acts for the owner exactly as the bearer does. A
#: credential worth that much does not get a month at rest in a browser profile because it
#: is convenient.
SESSION_MAX_AGE_S = 7 * 24 * 3600


def mint_session(token: str, *, now: int | None = None) -> str:
    """A cookie value that proves the holder knew `token`, and says when it stops counting.

    `<random id>.<expiry>.<HMAC of both, keyed by the API token>`.

    **What this is NOT, stated plainly because the first version of this docstring got it
    wrong and SECURITY.md repeated the error.** It is not a lower-privilege credential.
    `require_token` takes it wherever it takes the bearer, so whoever holds this cookie can
    do everything the bearer can. Saying otherwise made the thirty-day lifetime look free
    when it was not.

    What it actually buys, and each of these is real:

    * **The bearer is not in the page at all** (6.2). The sentence here used to be
      narrower — `/app` handed the token only to a caller that had proved it — and that
      stopped being enough the moment a PASSWORD became a way to prove it. There is
      nothing in the page now, so a stolen cookie is a session rather than a way to the
      credential four processes authenticate against.
    * **Four things revoke.** Rotating the bearer, changing the password — the key is
      `bearer || session_salt` and the salt rotates on every account write — the expiry,
      and signing out, which lists this one sid until its expiry
      (`core/security/signedout.py`) so a copy of the cookie stops counting at once.
    * **Expiry is enforced HERE, not by the browser.** `Max-Age` is advice a client may
      ignore or a copied cookie may outlive; the expiry is inside the signature, so the
      server refuses a stale one whatever the browser believes.
    * **`SameSite=Strict` and `HttpOnly`** keep another origin from riding it and page
      script from reading it — and `HttpOnly` is finally worth what it says, because there
      is no longer a credential sitting beside it in the DOM for the same script to take.

    `token` here is the KEY, not the bearer: callers pass `account.session_key(bearer)`.
    An empty one mints nothing — `session_is_valid` refuses the same case from the other
    side, because an HMAC keyed on "" is a signature anyone can forge.
    """
    if not token:
        return ""
    expires = int(time.time() if now is None else now) + SESSION_MAX_AGE_S
    sid = secrets.token_urlsafe(16)
    return f"{sid}.{expires}.{_sig('session', f'{sid}.{expires}', token)}"


def _sig(kind: str, payload: str, token: str) -> str:
    """HMAC over `<kind>:<payload>`. One namespace with one member in it, on purpose.

    THERE WERE TWO. A grant `<exp>.<nonce>.<sig>` signed the string `grant.<exp>.<nonce>`,
    which is exactly what a session cookie with `sid="grant"` signs — so `grant.` plus a
    grant verified as a session. Measured, not reasoned about, and the tag is what made the
    two disjoint by construction rather than by nobody thinking of it.

    The grant went with 6.2 and the tag stays, because it is what makes the NEXT thing
    signed with this key a different namespace instead of a collision somebody has to
    notice.
    """
    return hmac.new(token.encode("utf-8"), f"{kind}:{payload}".encode("utf-8"),
                    hashlib.sha256).hexdigest()


def session_is_valid(value: str | None, token: str, *, now: int | None = None) -> bool:
    """Does this cookie verify, and has it not expired? Fails closed on everything.

    No token, no cookie, a malformed one, a forged signature, a past expiry — all the same
    answer. `compare_digest` over BYTES because this is a signature check on
    attacker-supplied text and `compare_digest` raises on non-ASCII `str` (see
    `apiv1.tokens_match`, which carries the measurement).
    """
    if not token or not value:
        return False
    parts = value.split(".")
    if len(parts) != 3:
        return False
    sid, expires, sig = parts
    if not sid or not sig:
        return False
    try:
        deadline = int(expires)
    except ValueError:
        return False
    if deadline <= int(time.time() if now is None else now):
        return False
    expected = _sig("session", f"{sid}.{expires}", token)
    return secrets.compare_digest(sig.encode("utf-8"), expected.encode("utf-8"))


def served_the_shell(html: str) -> bool:
    """Is this mission control, or something else that happens to be HTML?

    ONE home for the mount-point spelling, next to the template that writes it. The
    previous arrangement is the argument for this one: the nightly sweep looked for
    `<div id="root"` while `_SHELL` writes `id=root` unquoted, so the check never matched
    the page it was written about and passed for years on an `<html>` fallback — which is
    also what made a login screen look like a working view. Two hand-spellings of one
    marker is that defect waiting to happen again.
    """
    return "id=root" in html or 'id="root"' in html


#: The sign-in frame's own marker, next to the template that writes it. `served_the_shell`
#: argues why a marker rather than a hand-spelled guess: the nightly sweep looked for
#: `<div id="root"` at a page that writes `id=root` unquoted, so it never matched and
#: passed for years.
SIGN_IN_MARKER = 'data-door="sign-in"'

#: The FIRST-RUN form's own marker, on the form rather than the frame. Both of these pages
#: are `data-door="sign-in"` at the frame — that is what `walked_the_sign_in_page` asks — so
#: telling a first run from a sign-in needs a second mark, and 6.2 is why it is not the form
#: action: a wall keyed on the action answered "no, that is the product" about the one screen
#: a fresh install actually shows.
SETUP_MARKER = 'data-door="first-run"'


def walked_the_sign_in_page(html: str) -> bool:
    """Did this instrument photograph the door instead of the product?

    A 200 carrying `<html>` and a populated `<main>`, so "did it load" and "is there text"
    both say yes about a page containing none of the product.

    ON THE FRAME'S MARKER AND NOT ON THE FORM, because there are two of these pages: a
    first run shows the command that makes the account and has no form at all. Keying on
    the form's action made this answer "no, that is the product" about the one screen a
    fresh install actually shows.
    """
    return not served_the_shell(html) and SIGN_IN_MARKER in html


def sign_in_page(env: str | None = None, chrome: Chrome = Chrome(),
                 error: str | None = None, setup: bool = False, next_path: str | None = None) -> str:
    # CHROME IS NOT OPTIONAL IN PRACTICE, and a caller that forgets it is the one a person
    # hits most: a wrong password flashed the browser's own default on a dark instance.
    """What `/app` answers a caller it has not recognised: the sign-in form, or, on a first
    run, the form that makes the account.

    SERVER-RENDERED rather than a view in the bundle, and that is not a preference: the
    bundle cannot render this. It needs a credential to fetch anything, and this is the
    page for the case where there is none. Keeping it in plain HTML also keeps it out of
    the build — a sign-in screen that only works after `npm run build` is a lockout waiting
    for the first fresh clone.

    `next_path` is where the person was going (`sign_in_next`): carried in a hidden field of the sign-in form, and the page goes there once
    signed in. It is checked again here (`safe_next`), so nothing but an app path ever reaches the field. The first-run form does not carry it:
    a new account goes to the first-run steps.
    """
    # THE SENTENCE SITS UNDER THE PASSWORD, and the element is always there: the script that keeps a refusal on the page writes into it, and a live region
    # that is added with its text already in it is not announced.
    note = f'<p class=bad id=err role=alert data-err>{html.escape(error) if error else ""}</p>'
    going = safe_next(next_path)
    carried = f'<input type=hidden name=next value="{html.escape(going, quote=True)}">' if going else ""
    body = (_fill(_SETUP, {"SETUP_MARK": SETUP_MARKER, "NOTE": note, "RESET": _reset()}) if setup
            else _fill(_FORM, {"NEXT": carried, "NOTE": note, "RESET": _reset()}))
    return _fill(_SIGN_IN, {"BODY": body, "TITLE": "set up" if setup else "sign in", "THEME_SCRIPT": THEME_SCRIPT,
                            "APP_META": _APP_META, "THEME": stamp(chrome), "ENV": html.escape(str(env or "unknown"), quote=True)})


def _fill(template: str, values: dict[str, str]) -> str:
    """`template` with each `__KEY__` of `values` filled in ONE PASS. Chained `.replace` calls re-read what an earlier one put in, so a name spelled
    `__THEME_SCRIPT__` had the theme script pasted into it; a single substitution never looks inside a value it inserted."""
    return re.sub("__(" + "|".join(map(re.escape, values)) + ")__", lambda m: values[m.group(1)], template)


#: WHERE A SIGNED-OUT VISITOR MAY BE SENT BACK TO: an app page on this address, never anywhere else. The sign-in form carries the page the person asked for and
#: the door sends them there once they are in, so the value is an attacker's to choose (`/app?next=...` is a link anyone can send). Nothing but a path under `/app`
#: gets through: no scheme, no host, no leading `//` or `/` plus a backslash (a browser reads both as "another site"), no control character, no `..` (the door would be walked out of `/app`), and
#: not the static files, which are not pages. Anything else is None, and the caller sends the person to `/app`.
_NEXT_MAX_CHARS = 512


def safe_next(value: object) -> str | None:
    """`value` as a same-origin path under `/app` (`/app/settings?tab=x`), or None. The fragment is dropped: it never reaches the server."""
    if not isinstance(value, str) or not value or len(value) > _NEXT_MAX_CHARS:
        return None
    if not value.isascii() or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in value):
        return None
    if not value.startswith("/") or value.startswith("//"):
        return None
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return None
    path = parts.path
    walked = unquote(path)
    if "\\" in walked or "//" in walked or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in walked):
        return None
    if any(segment in (".", "..") for segment in walked.split("/")):
        return None
    if walked != "/app" and not walked.startswith("/app/"):
        return None
    if walked == "/app/static" or walked.startswith("/app/static/"):
        return None
    return path + (f"?{parts.query}" if parts.query else "")


def sign_in_next(path: str, query: Iterable[tuple[str, str]] = (), hint: str | None = None) -> str | None:
    """Where the person asking for `path` (with `query`) was going, for the sign-in page that answers them: the `next` the page was sent back with (`hint`)
    when it is a safe one, else the page asked for. `/app` itself is where they land anyway, so it carries nothing. `said` and `next` are the page's own words and
    are not part of the page asked for."""
    going = safe_next(hint)
    if going or path == "/app":
        return going
    kept = [(key, value) for key, value in query if key not in ("said", "next")]
    asked = quote(path, safe="/:@!$&'()*+,;=-._~")
    return safe_next(asked + (f"?{urlencode(kept)}" if kept else ""))


#: The sentences a refused sign-in carries back to `/app` when scripts are off (`/app?said=<code>`). A closed set: the address names a code and never text, so no
#: link can put words of its own on this page.
SAID = {
    "wrong": "That username and password do not open this account.",
    "locked": "Too many wrong passwords from here. Wait a minute and try again.",
}


def page(env: str | None = None, chrome: Chrome = Chrome()) -> str:
    """Render mission control's shell. **It carries no credential** (6.2).

    The token used to be inlined here and read back by `lib/api.ts`. It is not any more:
    the browser proves itself with the session cookie it was handed at sign-in, which the
    door accepts on every route the bearer opens. What that buys is custody: the door's own
    full-privilege bearer — `deploy/mint-secrets.sh` writes it into `console.env` alone and
    the room deliberately has none — stops being written into a page that a script on it,
    an extension, or anything that can read the DOM could take. It is not a smaller
    privilege: the cookie acts for the owner exactly as the bearer did.

    THE THEME IS THE BROWSER'S OWN, never the server's: the one line `THEME_SCRIPT` in the head puts the theme this browser saved on `<html>` before the first
    paint (so there is no flash), and a browser that saved none follows its system. A theme kept here made one tap on a laptop recolour a phone whose OS was dark,
    and a sign-in page that stayed dark under a light system.

    `env` stamps `data-env` on `<html>` so the page knows which instance it belongs to
    before a single request completes. The live stream's hello frame carries the same
    value and is the authority — but it arrives a few hundred milliseconds in, and those
    are precisely the milliseconds in which the owner reads the screen and starts
    clicking. Dev and prod served byte-identical pages before this; the only way to tell
    them apart was the port in the address bar.

    THE NAME AND THE AVATAR ARE DATA, NEVER CODE: they ride in a `<script type="application/json">` block (`BOOT_ID`) that the bundle reads with
    `JSON.parse` (`frontend/src/kernel/lib/api.ts`), so no inline script carries a value and the CSP needs no nonce for them. The block's content is raw
    text, where entities are never decoded, so its escaping is `_inline_json` and never `html.escape` (a quote would reach the screen as `&quot;`).
    """
    boot = _inline_json({"name": chrome.name, "avatar": chrome.avatar})
    return _fill(_SHELL, {"BOOT": boot, "THEME_SCRIPT": THEME_SCRIPT, "APP_META": _APP_META, "THEME": stamp(chrome),
                          "ENV": html.escape(str(env or "unknown"), quote=True)})


#: The id of the shell's JSON block that carries the assistant's name and avatar to the bundle (`frontend/src/kernel/lib/api.ts: BOOT_ID`).
BOOT_ID = "oa-boot"


def _inline_json(value: object) -> str:
    """`value` as JSON that cannot leave the `<script>` element it sits in: `<`, `>` and `&` as their `\\u` escapes, so neither `</script>` nor `<!--`
    can appear, and every non-ASCII character (U+2028 and U+2029 among them) escaped by `ensure_ascii`. `JSON.parse` reads back the exact value."""
    return (json.dumps(value, ensure_ascii=True)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


#: What a browser needs to run the console as an app on a home screen, in the head of both pages that share the manifest (`/app/static/brand/site.webmanifest`): the bar's colour
#: (the page's own, `--bg` in `tokens.css`, light and dark), and the standalone flags that Safari reads from the page and not from the manifest. The status bar's style stays `default`,
#: so the clock and battery are drawn on a bar of their own and never over the console's top bar. No server decision keys on a device: every browser reads the same bytes.
_APP_META = """<meta name=theme-color content="#F5F5F7" media="(prefers-color-scheme: light)"><meta name=theme-color content="#0C0C0E" media="(prefers-color-scheme: dark)">
<meta name=mobile-web-app-capable content=yes><meta name=apple-mobile-web-app-capable content=yes><meta name=apple-mobile-web-app-status-bar-style content=default><meta name=apple-mobile-web-app-title content=OpenAssist>"""


#: `viewport-fit=cover` lets the console reach the screen's edges, so its bars pad themselves by `env(safe-area-inset-*)` (`frontend/src/kernel/shell/PhoneBars.tsx`) and nothing sits under a notch or the home indicator.
_SHELL = """<!doctype html>
<html lang=en data-env="__ENV__"__THEME__><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
__APP_META__
__THEME_SCRIPT__
<title>OpenAssist</title>
<link rel=icon type="image/png" sizes="32x32" href="/app/static/brand/favicon-32.png">
<link rel=icon type="image/svg+xml" sizes=any href="/app/static/brand/favicon.svg">
<link rel=apple-touch-icon href="/app/static/brand/apple-touch-icon.png">
<link rel=manifest href="/app/static/brand/site.webmanifest">
<link rel=stylesheet href="/app/static/tokens.css">
<link rel=stylesheet href="/app/static/dist/app.css">
</head>
<body>
<div id=root></div>
<noscript><p>Mission control needs JavaScript.</p></noscript>
<script type="application/json" id=oa-boot>__BOOT__</script>
<script type="module" src="/app/static/dist/app.js"></script>
</body></html>
"""


#: The sign-in page's one script, its own constant so the CSP can allow it by hash (`SCRIPT_HASHES`). It reads nothing the server put in it.
_DOOR_JS = """
/* A refusal stays on the page: the form is sent by fetch, a refusal is said under the password with the username kept and the cursor back in the password, and a
   success goes on to the page the person asked for (the form's hidden `next`, always an app path) or the product. On the first-run form a mismatch keeps the first
   password and empties only the second, so one slip is one retype. Without scripts the form posts as it always did and the door answers with a redirect back here
   carrying the same sentence. */
(function () {
  var form = document.querySelector("form.card");
  if (!form || !window.fetch) return;
  var err = form.querySelector("[data-err]"), go = form.querySelector("button[type=submit]");
  var again = form.querySelector("input[name=confirm]"), going = form.querySelector("input[name=next]");
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    /* A blank box is said at the box: nothing is sent to be refused by the server, and the cursor goes to the first box that wants words. */
    var blank = Array.prototype.filter.call(form.querySelectorAll("input"), function (box) { return box.type === "hidden" ? false : box.type === "password" ? box.value === "" : !box.value.trim(); })[0];
    if (blank) {
      err.textContent = blank.name === "username" ? "Enter your username." : blank.name === "confirm" ? "Type the password again." : "Enter your password.";
      blank.focus();
      return;
    }
    function said(text) {
      go.disabled = false; go.textContent = go.getAttribute("data-idle"); err.textContent = text;
      var passwords = form.querySelectorAll("input[type=password]");
      if (again && /not the same/i.test(text)) { again.value = ""; again.focus(); return; }
      passwords.forEach(function (box) { box.value = ""; });
      if (passwords.length) passwords[0].focus();
    }
    function sentence(text) { return text.charAt(0).toUpperCase() + text.slice(1); }
    if (again && again.value !== form.querySelector("input[name=password]").value) { said("Those two passwords are not the same. Type the second one again."); return; }
    var body = {};
    new FormData(form).forEach(function (value, key) { body[key] = value; });
    go.disabled = true; go.textContent = go.getAttribute("data-busy"); err.textContent = "";
    function onward() { var to = going ? going.value : "", app = to === "/app" || to.indexOf("/app/") === 0 || to.indexOf("/app?") === 0; return app && to.indexOf("//") < 0 && to.indexOf(String.fromCharCode(92)) < 0 && to.indexOf(" ") < 0 ? to : "/app"; }
    fetch(form.getAttribute("action"), { method: "POST", credentials: "same-origin", headers: { "content-type": "application/json", accept: "application/json" }, body: JSON.stringify(body) })
      .then(function (answer) { return answer.json().catch(function () { return {}; }).then(function (json) { return [answer, json]; }); })
      .then(function (pair) {
        if (pair[0].ok) { location.replace(onward()); return; }
        said(sentence(pair[1].detail || pair[1].hint || "That did not work, and nothing was changed."));
      })
      .catch(function () { said("This page could not reach the server. Nothing was sent."); });
  });
})();
"""


_SIGN_IN = """<!doctype html>
<html lang=en data-env="__ENV__"__THEME__><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
__APP_META__
__THEME_SCRIPT__
<title>OpenAssist · __TITLE__</title>
<link rel=icon type="image/png" sizes="32x32" href="/app/static/brand/favicon-32.png">
<link rel=icon type="image/svg+xml" sizes=any href="/app/static/brand/favicon.svg">
<link rel=apple-touch-icon href="/app/static/brand/apple-touch-icon.png">
<link rel=manifest href="/app/static/brand/site.webmanifest">
<link rel=stylesheet href="/app/static/tokens.css">
<style>
/* THE DOOR, IN CLARITY: the first-run steps' own composition (a centred column on the page ground, the lockup, a large title and a lead, one card), so the
   first screen and the last before the product look like one. Token names only, no literals: `tokens.css` owns the palette, the type and the space, and
   nothing else may declare a second one. Server-rendered because the bundle cannot render before a credential exists (see `sign_in_page`'s docstring). */
* { box-sizing:border-box; }
body { margin:0; min-height:100vh; background:var(--bg); color:var(--fg);
       font-family:var(--sans); font-size:var(--t-root-size); line-height:var(--t-root-lh); }
main[data-door="sign-in"] { min-height:100vh; display:grid; place-items:center; padding:var(--s-6) var(--s-4); }
.wbox { width:100%; max-width:26rem; }
.brand { display:flex; align-items:center; justify-content:center; gap:var(--s-3); padding-bottom:var(--s-6); color:var(--fg); text-decoration:none; }
.brand svg { flex-shrink:0; }
.mark { color:var(--fg); }
.mark .frame { fill:none; stroke:currentColor; stroke-width:2.1; }
.mark .pane { fill:var(--brand); }
.brand .word { font-size:1.375rem; font-weight:600; }
h1 { margin:0; text-align:center; font-size:var(--t-greeting-size); line-height:var(--t-greeting-lh); letter-spacing:var(--t-greeting-track); font-weight:var(--t-greeting-weight); }
.lead { margin:var(--s-2) 0 var(--s-5); text-align:center; color:var(--fg-dim); font-size:var(--t-lead-size); line-height:var(--t-lead-lh); }
form.card { background:var(--surface); border-radius:var(--r-card); box-shadow:var(--shadow-1); padding:var(--s-5); }
.fields { display:flex; flex-direction:column; gap:var(--s-4); margin-bottom:var(--s-4); }
label { display:block; margin-bottom:var(--s-1); color:var(--fg-dim); font-size:var(--t-ui-size); font-weight:600; }
.help { margin:var(--s-1) 0 0; color:var(--fg-dimmer); font-size:var(--t-meta-size); }
input { width:100%; min-height:2.75rem; padding:0 var(--s-3); font:inherit; font-size:1rem; color:var(--fg); background:var(--surface);
        border:1px solid var(--line-ctl); border-radius:var(--r-in); }
input::placeholder { color:var(--fg-dimmer); }
input:focus { border-color:var(--brand); outline:0; }
:focus-visible { outline:2px solid var(--focus); outline-offset:2px; }
input:focus-visible { outline-offset:0; }
button { width:100%; min-height:2.75rem; padding:0 var(--s-4); font:inherit; font-weight:600; cursor:pointer; border:0; border-radius:var(--r-in);
         background:var(--brand); color:var(--brand-ink); }
button:disabled { opacity:.6; cursor:progress; }
.bad { margin:0 0 var(--s-4); color:var(--stop); font-size:var(--t-ui-size); }
.bad:empty { display:none; }
.foot { margin:var(--s-5) 0 0; color:var(--fg-dimmer); font-size:var(--t-meta-size); line-height:var(--t-meta-lh); text-align:center; }
.foot code, .reset code { font-family:var(--mono); background:var(--surface); border-radius:var(--r-s); padding:0 var(--s-1); overflow-wrap:anywhere; }
.reset { margin:var(--s-2) 0 0; color:var(--fg-dimmer); font-size:var(--t-meta-size); line-height:var(--t-meta-lh); text-align:center; }
.reset summary { display:inline-block; cursor:pointer; color:var(--fg-dim); text-decoration:underline; text-underline-offset:2px; }
.reset p { margin:var(--s-2) 0 0; }
@media (max-width:30rem) { form.card { padding:var(--s-4); } }
</style>
</head>
<body>
<main data-door="sign-in">
<div class="wbox">
<div class="brand" role="img" aria-label="OpenAssist"><svg class="mark" viewBox="0 0 24 24" width="28" height="28" aria-hidden="true"><rect class="frame" x="3.5" y="3.5" width="17" height="17" rx="3"/><rect class="pane" x="12" y="12" width="5.5" height="5.5" rx="1.2"/></svg><span class="word">OpenAssist</span></div>
__BODY__
</div>
</main>
<script>""" + _DOOR_JS + """</script>
</body></html>
"""


#: How a password is reset, behind one tap: the plain sentence above it says what it is, and this is the command, for the person who needs it. The command itself is the one
#: `openassist account password` is (`tests/cli/test_account_password.py`): the new password goes in on standard input, never on the command line.
_RESET = """<details class=reset><summary>Show the command</summary>
<p>On the computer OpenAssist runs on, run <code>printf %s "$NEW_PASSWORD" | docker exec -i __CONTAINER__ openassist account password</code> (put <code>sudo</code> before <code>docker</code> if it needs it). The new password goes in on standard input.</p></details>"""


def _reset() -> str:
    """The command above, for THIS stack's console: on a second stack the default container is another instance's, and the password it resets is not this one's. A name that is not one compose makes is never printed (`core.util.stack`)."""
    return _fill(_RESET, {"CONTAINER": html.escape(stack.console_container(), quote=True)})


#: The sign-in form. `autocomplete` is spelled so a password manager offers to keep it: the alternative is the owner choosing a password short enough to retype, which
#: is the one thing an eight-character floor cannot stop. `__NOTE__` sits under the password, where a refusal is read.
_FORM = """<h1>Welcome back.</h1>
<p class=lead>Sign in to your private assistant.</p>
<form class=card method=post action="/api/v1/login">
<div class=fields>
<div class=field><label for=username>Username (not your email)</label><input id=username name=username autocomplete=username autofocus></div>
<div class=field><label for=password>Password</label><input id=password type=password name=password autocomplete=current-password aria-describedby=err></div>
</div>
__NEXT____NOTE__
<button type=submit data-idle="Sign in" data-busy="Signing in…">Sign in</button>
</form>
<p class=foot>Forgotten it? You can set a new one from the computer OpenAssist runs on. It asks for no old password, and it signs out every browser.</p>
__RESET__"""


#: WHAT A FIRST RUN SAYS, and it is a form. It used to print the command that makes the account, because making one took the bearer the deployment handed the process
#: and a page cannot hold one; the one screen a new instance shows a person should not send them to a terminal to read a runbook. `POST /api/v1/setup` is reachable
#: without a credential until an account exists (`core/api/v1/account.setup_is_reachable` is where who-may-ask is decided and what it costs is written down).
#: `autocomplete=new-password` and not `current-password`, so a manager offers to GENERATE one here rather than filling a password from somewhere else; `confirm` is
#: checked by the route, because a typo in the one password nobody has typed before is a lockout.
_SETUP = """<h1>Make your account.</h1>
<p class=lead>Nobody has made an account yet. This is the only account, and it signs you in. Keep the password safe.</p>
<form class=card method=post action="/api/v1/setup" __SETUP_MARK__>
<div class=fields>
<div class=field><label for=username>Username</label><input id=username name=username autocomplete=username autofocus></div>
<div class=field><label for=password>Password</label><input id=password type=password name=password autocomplete=new-password aria-describedby="hint err"><p id=hint class=help>8 characters or more.</p></div>
<div class=field><label for=confirm>Password again</label><input id=confirm type=password name=confirm autocomplete=new-password></div>
</div>
__NOTE__
<button type=submit data-idle="Create account" data-busy="Creating…">Create account</button>
</form>
<p class=foot>Only the first account can be made here. After that this form is gone for good; to change the password later, set a new one from the computer OpenAssist runs on.</p>
__RESET__"""



def _sha256_source(script: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii") + "'"


#: The only inline scripts any console page may run: the theme line both pages carry and the sign-in page's own script, each allowed by the hash of its
#: exact text. Neither carries a value from the server, so the hashes are fixed per build. Anything else inline, a value or an injected `<script>`, is refused.
SCRIPT_HASHES = (_sha256_source(THEME_JS), _sha256_source(_DOOR_JS))

#: The console's Content-Security-Policy, stamped on every response the door sends (`core/api/door.py: _SecurityHeaders`). A second wall behind the renderer:
#: - script-src: this origin's files and the two hashed inline scripts; no inline handler, no `javascript:` URL, no `data:` or `blob:` script.
#: - img-src, font-src, connect-src: this origin only (plus `data:` and `blob:` images), so a page cannot fetch, image or font a value out to another host.
#: - style-src allows inline styles, because the dialogs' scroll lock (Radix, through react-remove-scroll) writes a `<style>` element at run time. A style can
#:   only reach other hosts through url() or @import, which img-src, font-src and style-src's own 'self' hold to this origin.
#: - object-src 'none', base-uri 'none', form-action 'self', and frame-ancestors 'none' (no other page may frame the door).
CONTENT_SECURITY_POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self' " + " ".join(SCRIPT_HASHES),
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))

#: The CSP of a page the model wrote (`save_report`, `GET /sessions/{id}/reports/{rid}`), the one a route may send in place of the door's
#: (`core/api/door.py: _SecurityHeaders`). A bare `sandbox`: no script runs, the page has an opaque origin (no cookie, no same-origin call), and no
#: form or popup opens; `default-src 'none'` loads nothing, from anywhere, but inline styles and `data:` images.
REPORT_CONTENT_SECURITY_POLICY = "; ".join((
    "sandbox",
    "default-src 'none'",
    "style-src 'unsafe-inline'",
    "img-src data:",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
))
#: What a downloaded report opens with, ahead of the page: a file opened from disk carries no header, and a meta CSP holds there (a later, looser one cannot
#: loosen it). `sandbox` and `frame-ancestors` do nothing in a meta, so it carries the rest.
REPORT_DOWNLOAD_HEAD = ('<!doctype html><meta http-equiv="Content-Security-Policy" content="'
                        + "; ".join(d for d in REPORT_CONTENT_SECURITY_POLICY.split("; ") if d.split()[0] not in ("sandbox", "frame-ancestors")) + '">\n')

#: Every header the door stamps on every response. `X-Frame-Options` is for browsers without `frame-ancestors`. `Referrer-Policy: same-origin` and not
#: `no-referrer`: a link out carries no address of the console, while a same-origin `fetch` POST keeps its `Origin` header, which `no-referrer` would turn
#: into `Origin: null` and `core/api/v1/_base.same_origin` would refuse.
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}

def build_info() -> dict:
    """What the bundle was built from, or why we cannot say.

    A local build can lag the `.tsx` beside it; `tests/contract/test_frontend_bundle.py` fails
    when this hash does not match a fresh read of `frontend/src`.
    """
    info = STATIC / "dist" / "buildinfo.json"
    if not info.exists():
        return {"built": False, "why": "no bundle — run `npm run build` in frontend/"}
    try:
        return {"built": True, **json.loads(info.read_text(encoding="utf-8"))}
    except (OSError, ValueError) as exc:
        return {"built": False, "why": f"{type(exc).__name__}: {exc}"}


def source_hash() -> str:
    """Fingerprint of everything the bundle is built FROM.

    Deliberately not `git status`: an uncommitted edit is still an edit, and the question
    this answers is "does the shipped bundle correspond to the code in this working tree",
    which has nothing to do with what has been committed.
    """

    root = STATIC.parent.parent.parent / "frontend"
    digest = hashlib.sha256()
    parts = []
    for name in ("package-lock.json", "vite.config.ts", "tsconfig.json", "index.html"):
        parts.append(root / name)
    if (root / "src").is_dir():
        parts.extend(sorted((root / "src").rglob("*")))
    for path in parts:
        if not path.is_file():
            continue
        digest.update(str(path.relative_to(root)).encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()
