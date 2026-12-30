"""The page shell and the static mount, driven over HTTP: what a stranger and the owner are served."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db

needs_bundle = pytest.mark.usefixtures("bundle")

#: The token `served` mints, named once so the tests that must present it cannot drift
#: from the fixture that sets it.
SHELL_TOKEN = "app-shell-token"


@pytest.fixture()
def served(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", SHELL_TOKEN)
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return TestClient(create_app(path))


def test_the_token_file_is_actually_reachable_over_http(served):
    """The shell links tokens.css as its own `<link>`, outside the bundle."""
    # WITH the bearer.
    from core.views.surfaces import ui as ui_mod

    page = served.get("/app", headers={"Authorization": f"Bearer {SHELL_TOKEN}"})
    assert page.status_code == 200
    assert ui_mod.served_the_shell(page.text), "not the shell — this is /app's sign-in page"
    assert "/app/static/tokens.css" in page.text, "the shell no longer links the token file"
    response = served.get("/app/static/tokens.css")
    assert response.status_code == 200
    assert "--signal" in response.text, "tokens.css served but empty of tokens"


def test_the_static_mount_cannot_be_walked_out_of(served):
    """`/app/static` is a directory mount on a process that holds an API token and a database."""
    assert served.get("/app/static/../../apiv1.py").status_code in (404, 400)


@pytest.mark.parametrize("path", [
    "/app/static/%2e%2e/%2e%2e/views/surfaces/ui.py",
    "/app/static/..%2f..%2fviews%2fsurfaces%2fui.py",
    "/app/static/%2e%2e/%2e%2e/%2e%2e/core/views/surfaces/ui.py",
])
def test_the_static_mount_refuses_an_encoded_traversal(served, path):
    """The case above is vacuous on its own: the client normalises a literal `../../` before the request leaves."""
    got = served.get(path)
    assert got.status_code in (404, 400), (path, got.status_code)
    assert "def page(" not in got.text, "the mount served a source file from outside itself"


def test_every_answer_carries_the_full_content_security_policy(served):
    """The CSP backs up the renderer: no script but this origin's files and the two hashed inline ones."""
    from core.views.surfaces import ui as ui_mod

    shell = served.get("/app", headers={"Authorization": f"Bearer {SHELL_TOKEN}"})
    stranger = served.get("/app", headers={"Authorization": ""})
    assert ui_mod.served_the_shell(shell.text), "not the shell"
    assert ui_mod.walked_the_sign_in_page(stranger.text), "not the sign-in page"

    answers = {
        "the app shell": shell,
        "the sign-in page": stranger,
        "a deep link": served.get("/app/runs/deep-link"),
        "a static file": served.get("/app/static/tokens.css"),
        "a JSON route": served.get("/api/v1/health"),
        "a 404": served.get("/api/v1/nowhere"),
        "a foreign Host": served.get("/app", headers={"Host": "rebound.example.com"}),
    }
    for what, got in answers.items():
        policy = dict(part.strip().split(" ", 1) for part in got.headers.get("content-security-policy", "").split(";") if part.strip())
        assert policy.get("default-src") == "'self'", what
        assert policy.get("script-src", "").split() == ["'self'", *ui_mod.SCRIPT_HASHES], what
        assert policy.get("img-src") == "'self' data: blob:", what
        assert policy.get("font-src") == policy.get("connect-src") == "'self'", what
        assert policy.get("object-src") == policy.get("base-uri") == policy.get("frame-ancestors") == "'none'", what
        assert policy.get("form-action") == "'self'", what
        assert got.headers.get("x-frame-options") == "DENY", what
        assert got.headers.get("x-content-type-options") == "nosniff", what
        assert got.headers.get("referrer-policy") == "same-origin", what


def _inline_scripts(page: str) -> list[str]:
    """Every script the browser would RUN from inside `page` (no `src`, and no data type such as `application/json`), as the exact text it hashes."""
    import re

    found = []
    for attrs, body in re.findall(r"<script\b([^>]*)>(.*?)</script>", page, flags=re.S | re.I):
        kind = re.search(r"type=[\"']?([^\"'\s>]+)", attrs)
        if "src=" in attrs or (kind and kind.group(1).lower() not in ("module", "text/javascript")):
            continue
        found.append(body)
    return found


def test_every_inline_script_the_console_serves_is_allowed_by_its_csp():
    """THE APP STILL LOADS under the CSP: each script a served page runs inline is one the policy names by its hash."""
    import base64
    import hashlib

    from core.views.surfaces import ui
    from core.views.surfaces.chrome import THEME_JS, Chrome

    shell = ui.page(env="dev", chrome=Chrome(name="Ada", avatar="initial"))
    pages = {"the shell": shell, "the sign-in page": ui.sign_in_page(env="dev", error="That did not work.", next_path="/app/runs"),
             "the first-run page": ui.sign_in_page(env="dev", setup=True)}
    for what, page in pages.items():
        scripts = _inline_scripts(page)
        assert scripts, what
        for body in scripts:
            digest = "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"
            assert digest in ui.SCRIPT_HASHES, f"{what} runs an inline script the CSP refuses: {body[:80]!r}"
    assert _inline_scripts(shell) == [THEME_JS], "the shell grew an inline script"


@pytest.mark.parametrize("name,avatar", [
    ('</script><script>alert(1)</script>', '"</script><script>alert(1)</script>'),
    ("__THEME_SCRIPT__ __BOOT__ __ENV__", "__THEME_SCRIPT__"),
    ("<!--<script>", "x\u2028y\u2029z"),
    ('Say "hi" & <b>', "mark"),
])
def test_no_name_or_avatar_can_leave_the_shells_data_block_or_fill_another_slot(name, avatar):
    """The avatar went into an inline script raw."""
    import json
    import re

    from core.views.surfaces import ui
    from core.views.surfaces.chrome import THEME_SCRIPT, Chrome

    page = ui.page(env="dev", chrome=Chrome(name=name, avatar=avatar))
    assert page.count("<script") == 3 and page.count("</script>") == 3, page
    assert page.count(THEME_SCRIPT) == 1, "a name filled another slot"
    assert "<!--" not in page and "\u2028" not in page and "\u2029" not in page
    block = re.search(r'<script type="application/json" id=' + ui.BOOT_ID + r">(.*?)</script>", page, flags=re.S)
    assert block, "the data block is missing or was closed early"
    assert json.loads(block.group(1)) == {"name": name, "avatar": avatar}


def test_a_name_cannot_fill_another_slot_of_the_sign_in_page():
    """The sign-in page is filled in one pass too: an error spelled like a slot stays those words."""
    from core.views.surfaces import ui
    from core.views.surfaces.chrome import THEME_SCRIPT

    page = ui.sign_in_page(error="__THEME_SCRIPT__ __BODY__ __RESET__")
    assert page.count(THEME_SCRIPT) == 1 and "__THEME_SCRIPT__ __BODY__ __RESET__" in page


def test_the_shell_stamps_only_allowlisted_looks():
    """data-density is a selector; an arbitrary string stamped into it styles the page as no density at all."""
    from core.views.surfaces import ui as ui
    from core.views.surfaces.chrome import Chrome

    assert 'data-density="compact"' in ui.page(chrome=Chrome(density="compact"))
    assert "data-density" not in ui.page()
    assert "data-density" not in ui.page(chrome=Chrome(density="comfortable")), (
        "comfortable is the ABSENCE of the attribute, not a value of it")
    assert "data-density" not in ui.page(chrome=Chrome(density="<script>alert(1)</script>"))


def test_the_assistants_name_reaches_the_page_unmangled():
    """A `<script>` element's content is raw text where entities are never decoded."""
    from core.views.surfaces import ui as ui
    from core.views.surfaces.chrome import Chrome

    quoted = ui.page(chrome=Chrome(name='Say "hi"'))
    assert '"Say \\"hi\\""' in quoted, "a quote in the name was entity-escaped into the page"
    assert "&quot;" not in quoted
    assert '{"name": "Assistant", "avatar": "mark"}' in ui.page(), (
        "the default name is not the one the server's own registry declares")


def test_the_python_shell_is_still_a_shell():
    """720 lines of UI inside a Python string is what ADR-002 was written to end."""
    from core.views.surfaces import ui as ui

    rendered = ui.page(env="dev")
    assert '/app/static/tokens.css' in rendered, "tokens.css is linked outside the bundle"
    assert 'src="/app/static/dist/app.js"' in rendered and 'type="module"' in rendered
    assert ui.served_the_shell(rendered), "the bundle has nothing to mount into"
    assert "<style>" not in rendered, "the shell grew a stylesheet no toolchain can see"
    assert "function" not in rendered, "the shell grew logic; logic belongs in frontend/src"
    assert len(rendered.splitlines()) < 25, (
        f"the shell is {len(rendered.splitlines())} lines and growing a second UI inside it")


def test_the_shell_runs_as_a_home_screen_app_and_the_manifest_scopes_it():
    """The phone is the console added to the home screen (`docs/specs/phone.md`): the page reaches the screen's edges (its bars pad by the safe-area insets), says it is an app,
    and carries the bar's colour for both looks; the manifest names the app and its scope. Every browser is served the same bytes."""
    import json

    from core.views.surfaces import ui as ui

    for rendered in (ui.page(env="dev"), ui.sign_in_page(env="dev")):
        assert rendered.count('<meta name=theme-color') == 2 and 'media="(prefers-color-scheme: dark)"' in rendered
        for meta in ("mobile-web-app-capable content=yes", "apple-mobile-web-app-capable content=yes", "apple-mobile-web-app-status-bar-style content=default"):
            assert meta in rendered, meta
    assert "viewport-fit=cover" in ui.page(env="dev"), "without it `env(safe-area-inset-*)` is zero and the bars sit under the notch"
    manifest = json.loads((ui.static_dir() / "brand" / "site.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone" and manifest["scope"] == "/" and manifest["id"].startswith("/app")
    assert manifest["start_url"].startswith("/app"), "the app opens inside the console"


@needs_bundle
def test_the_bundle_is_never_served_from_cache_without_asking(served):
    """This has already gone wrong once: a release shipped without the microphone control on screen."""
    for asset in ("/app/static/dist/app.js", "/app/static/dist/app.css",
                  "/app/static/tokens.css"):
        response = served.get(asset)
        assert response.status_code == 200, f"{asset} is not served at all"
        cache = (response.headers.get("cache-control") or "").lower()
        etag = response.headers.get("etag")
        assert "no-cache" in cache or "max-age=0" in cache, f'{asset} is served as {cache!r}'
        # The header is only affordable because revalidation is cheap. Without an ETag,
        # `no-cache` would mean re-downloading 195 KB on every page load.
        assert etag, f"{asset} has no ETag, so must-revalidate costs a full refetch"
