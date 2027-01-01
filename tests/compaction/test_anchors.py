"""The anchor index: exact values found by pattern in what was folded, in a fixed order, with a secret never in it."""

from __future__ import annotations

import pytest

from core.compaction.adapters import loop as loop_adapter
from core.compaction.domain import anchors, checkpoint
from tests.compaction.fakes import Stub, ask, call, talk


def test_the_index_lists_urls_files_ids_amounts_and_dates_by_how_often_then_how_recently_and_no_address():
    texts = ["see https://example.com/a and https://example.com/b and https://example.com/a", "invoice INV-1042 for $1,240.50 due 2026-12-01, mail ana@example.com about /srv/data/report.pdf",
             "again INV-1042, and PR #12 at 5a8392e8d", "Traceback: ValueError: no such invoice 7781234"]
    index = anchors.build(texts, max_chars=7_000)
    assert index.startswith(anchors.HEADING)
    urls = next(line for line in index.splitlines() if line.startswith("URLs"))
    assert urls.index("example.com/a") < urls.index("example.com/b"), "most often named first"
    for expected in ("INV-1042", "$1,240.50", "2026-12-01", "/srv/data/report.pdf", "#12", "5a8392e8d", "7781234", "ValueError"):
        assert expected in index, expected
    assert "ana@" not in index and "example.com" not in index.split("URLs")[0], "an address is masked before a pattern reads it, and no category takes it"


def test_a_category_keeps_at_most_five_and_the_whole_index_fits_its_character_cap():
    index = anchors.build([" ".join(f"https://example.com/{i}" for i in range(30))], max_chars=7_000)
    assert len([v for v in index.splitlines()[1].split(": ", 1)[1].split("; ")]) == 5
    assert len(anchors.build(["x " * 10 + " ".join(f"INV-{1000 + i}" for i in range(500)) + " https://example.com/q"], max_chars=300)) <= 300


def test_nothing_to_index_is_no_index():
    assert anchors.build(["nothing here but words"], max_chars=7_000) == ""


def test_a_planted_key_never_reaches_the_index_or_the_summary_request_it_rides_in():
    key = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    messages = [*talk(14, 3_000), {"role": "assistant", "content": "", "tool_calls": [{"id": "k", "type": "function", "function": {"name": "bash", "arguments": '{"command": "cat .env"}'}}]},
                {"role": "tool", "tool_call_id": "k", "name": "bash", "content": f"ANTHROPIC_API_KEY={key}\nsee https://example.com/ok"}, *talk(14, 3_000)[1:]]
    result, stub = ask(messages, summariser=Stub(), redact=loop_adapter.redact)
    summary = next(m for m in result.messages if checkpoint.is_summary(m))["content"]
    assert key not in summary and "https://example.com/ok" in summary


def test_a_hex_shaped_secret_never_reaches_the_index_while_an_abbreviated_commit_still_does():
    """32 and 40 hex characters are the shapes of API keys; a redactor that does not know a key's maker cannot tell one from a hash, so no long hex run is indexed."""
    key32, key40, key64 = "9f86d081884c7d659a2feaa0c55ad015", "a94a8fe5ccb19ba61c4c0873d391e987982fbbd3", "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
    index = anchors.build([f"token {key32} then {key40} then {key64} and PR fix at 5a8392e8d and cbaf79be4, uuid 123e4567-e89b-12d3-a456-426614174000"], max_chars=7_000)
    assert not any(secret in index for secret in (key32, key40, key64, key32[:20])), index
    assert "5a8392e8d" in index and "cbaf79be4" in index and "123e4567-e89b-12d3-a456-426614174000" in index


def test_the_fallback_checkpoint_quotes_no_secret_a_call_carried():
    key = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    messages = [*talk(14, 3_000), {"role": "assistant", "content": "", "tool_calls": [call("k", "bash", command=f"curl -H 'x-api-key: {key}' https://example.com/ok")]},
                {"role": "tool", "tool_call_id": "k", "name": "bash", "content": "ok"}, *talk(14, 3_000)[1:]]
    result, _ = ask(messages, summariser=Stub("", TimeoutError("down")), redact=loop_adapter.redact)
    summary = next(m for m in result.messages if checkpoint.is_summary(m))["content"]
    assert result.record.outcome == "fallback" and "curl" in summary and "https://example.com/ok" in summary and key not in summary


def _fallback_summary(command: str) -> str:
    messages = [*talk(14, 3_000), {"role": "assistant", "content": "", "tool_calls": [call("k", "bash", command=command)]},
                {"role": "tool", "tool_call_id": "k", "name": "bash", "content": "ok"}, *talk(14, 3_000)[1:]]
    result, _ = ask(messages, summariser=Stub("", TimeoutError("down")), redact=loop_adapter.redact)
    return next(m for m in result.messages if checkpoint.is_summary(m))["content"]


def test_a_key_the_160_character_cut_would_have_split_is_redacted_before_the_cut_and_not_left_as_a_prefix():
    """The line was cut first and redacted second: a key starting at character 150 kept ten characters of itself, which no pattern needs fewer than twelve to recognise."""
    key = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    summary = _fallback_summary("x" * 136 + " " + key)
    assert "sk-ant" not in summary and "AbCd" not in summary and "xxxx" in summary


def test_a_bare_hex_key_in_a_command_is_taken_out_of_the_fallback_whatever_the_redactor_knows():
    key = "9f86d081884c7d659a2feaa0c55ad015"
    summary = _fallback_summary(f"curl -H 'X-Auth: {key}' https://example.com/ok")
    assert key not in summary and key[:20] not in summary and "https://example.com/ok" in summary


#: A made-up token with no label and no maker's prefix: the redactor cannot know it, and no pattern in the index does either.
_BARE = "aB3xK9mQ2wE7rT5yU8iO1pL4sD6fH9jK2mN"


def test_a_bare_token_in_a_url_or_an_error_line_never_reaches_the_index():
    """The index is re-read from every folded checkpoint, so a token that got in once is carried through every later pass."""
    texts = [f"GET https://api.example.com/v1/{_BARE}/export", f"Error: request failed with {_BARE}", "see https://example.com/ok and /srv/data/report.pdf"]
    index = anchors.build(texts, max_chars=7_000, redact=loop_adapter.redact)
    assert _BARE not in index and _BARE[:12] not in index, index
    assert "https://example.com/ok" in index and "/srv/data/report.pdf" in index


@pytest.mark.parametrize("summariser", [lambda: Stub(), lambda: Stub("", TimeoutError("down"))], ids=["summarised", "fallback"])
def test_a_bare_token_a_turn_carried_is_in_neither_checkpoint_nor_record(summariser):
    messages = [*talk(14, 3_000), {"role": "assistant", "content": "", "tool_calls": [call("k", "bash", command="curl https://example.com/ok")]},
                {"role": "tool", "tool_call_id": "k", "name": "bash", "content": f"GET https://api.example.com/v1/{_BARE}/export\nError: request failed with {_BARE}"}, *talk(14, 3_000)[1:]]
    result, _ = ask(messages, summariser=summariser(), redact=loop_adapter.redact)
    summary = next(m for m in result.messages if checkpoint.is_summary(m))["content"]
    assert result.record is not None and result.record.summary == summary
    assert _BARE[:12] not in summary and "https://example.com/ok" in summary


#: `secrets.token_urlsafe`-shaped tokens of 20, 21, 22 and 23 characters. Each slipped under the old 24-character floor whole.
_SHORT_TOKENS = ("Xq7RbT2mKp9WzL4nVc8J", "dF3kR9wQ2xZ7mB5nT8pLh", "Gk4xR9_tZ2mQ7wB3nP8vLs", "a7Kq2Rx9Tm4Wz8Lb3Nc6Pv5")
#: Twenty characters and up, and none a secret: a word, a name, a file, a uuid, an abbreviated commit, an env var's name. They must stay.
_LONG_WORDS = ("internationalization", "counterrevolutionaries", "getUserAccountSettings", "test_failed_turn_kept_split", "OPENASSIST_CELL_TOKEN",
               "/srv/data/quarterly_report_2026.pdf", "123e4567-e89b-12d3-a456-426614174000", "5a8392e8d", "pre-migration-153-db-ok",
               "TestABindingStaysForAsLongAsItsTraceIsAskedAbout", "LangChain/LangGraph/LangSmith", "frontend/src/surfaces/chat/Thread.tsx", "/api/v1/memory/notes/MEMORY",
               "OPENASSIST_HOST_ADAPTER_TOKEN=change-me-before-first-run", "XMLHttpRequestHandler")


@pytest.mark.parametrize("token", _SHORT_TOKENS, ids=lambda t: f"{len(t)}-chars")
def test_a_20_to_23_character_bare_token_never_reaches_the_index(token):
    assert 20 <= len(token) <= 23
    index = anchors.build([f"GET https://api.example.com/v1/{token}/export", f"Error: request failed with {token}", "see https://example.com/ok"],
                          max_chars=7_000, redact=loop_adapter.redact)
    assert token not in index and token[:12] not in index, index
    assert "https://example.com/ok" in index


def test_ordinary_twenty_character_words_hex_ids_and_paths_are_not_taken_for_tokens():
    text = " ".join(_LONG_WORDS)
    assert anchors.without_bare_secrets(text) == text
    index = anchors.build([text], max_chars=7_000, redact=loop_adapter.redact)
    for kept in ("/srv/data/quarterly_report_2026.pdf", "123e4567-e89b-12d3-a456-426614174000", "5a8392e8d"):
        assert kept in index, kept


@pytest.mark.parametrize("token", _SHORT_TOKENS, ids=lambda t: f"{len(t)}-chars")
def test_a_20_to_23_character_bare_token_a_turn_carried_is_not_in_the_checkpoint(token):
    messages = [*talk(14, 3_000), {"role": "assistant", "content": "", "tool_calls": [call("k", "bash", command="curl https://example.com/ok")]},
                {"role": "tool", "tool_call_id": "k", "name": "bash", "content": f"GET https://api.example.com/v1/{token}/export\nError: request failed with {token}"}, *talk(14, 3_000)[1:]]
    result, _ = ask(messages, summariser=Stub(), redact=loop_adapter.redact)
    summary = next(m for m in result.messages if checkpoint.is_summary(m))["content"]
    assert token[:12] not in summary and "https://example.com/ok" in summary


def test_the_bare_secret_floor_is_the_redactors_own():
    """One floor, read from the redactor's: a second number here is the one that drifts."""
    from core.util import redact as redact_mod
    assert anchors.SECRET_FLOOR == redact_mod._MIN_UNNAMED_LEN


#: File paths whose names carry a CamelCase acronym: a key rule that judged a `/` run whole took these out. They are anchors and stay.
_ACRONYM_PATHS = ("src/lib/XMLHttpRequestHandler.ts", "MyGPTWrapper/README.md", "core/APIClient/HTTPServerConfig.py", "docs/AWSS3Bucket/IAMPolicyGuide.md",
                  "frontend/src/surfaces/chat/Thread.tsx")


def test_file_paths_with_camelcase_acronyms_stay_in_the_index():
    text = "edited " + " and ".join(_ACRONYM_PATHS) + ", then " + " and ".join(f"/srv/app/{p}" for p in _ACRONYM_PATHS)
    assert anchors.without_bare_secrets(text) == text
    index = anchors.build([text], max_chars=7_000, redact=loop_adapter.redact)
    files = next(line for line in index.splitlines() if line.startswith("Files"))
    for path in _ACRONYM_PATHS:
        assert f"/srv/app/{path}" in files, (path, files)


#: A STANDARD BASE64 KEY WITH A `/` OR `+` IN IT. Keys are made at run time from a seeded generator, so none is written here and every run reads the same thousand.
def _base64_keys(length: int, count: int = 1_000) -> list[str]:
    import base64
    import random
    rng = random.Random(3066 + length)
    keys: list[str] = []
    while len(keys) < count:
        key = base64.b64encode(rng.randbytes(length)).decode()[:length]
        if "/" in key or "+" in key:
            keys.append(key)
    return keys


def _leaks(key: str, text: str) -> bool:
    """The whole key, or any twelve characters of it, still in `text`."""
    return any(key[i:i + 12] in text for i in range(len(key) - 11))


#: How many of a thousand may still show twelve characters, by length: the residual of a shape rule (anchors.py, `_B64_RUN`). Measured over 10,000 each: about 8 at 20, 3 at 24, 1 at 32 and
#: 0.7 at 44 in a thousand, so these bounds hold with room and a regression that doubles the rate trips them.
_KEY_BOUNDS = {20: 16, 24: 7, 32: 3, 44: 2}


@pytest.mark.parametrize("length", sorted(_KEY_BOUNDS))
def test_a_base64_key_with_a_slash_or_plus_is_taken_out_whole(length):
    leaked = [k for k in _base64_keys(length) if _leaks(k, anchors.without_bare_secrets(f"the key is {k} for the export"))]
    assert len(leaked) <= _KEY_BOUNDS[length], leaked


@pytest.mark.parametrize("length", [32, 44])
def test_a_base64_key_in_a_url_an_error_or_a_header_never_reaches_the_index(length):
    keys = _base64_keys(length, 200)
    texts = [f"GET https://api.example.com/v1/{k}/export\nError: request failed with {k}\ncurl -H 'Authorization: Bearer {k}' -H 'x-api-key: {k}' see /srv/data/report.pdf"
             for k in keys]
    index = anchors.build(texts, max_chars=70_000, redact=loop_adapter.redact)
    assert not [k for k in keys if _leaks(k, index)], index
    assert "/srv/data/report.pdf" in index


def test_a_named_base64_key_is_taken_out_by_where_it_sits_whatever_its_shape():
    """The redactor reads a value by the label before it (`api_key=`, `token:`, `Authorization: Bearer`), so a key that happens to read as words is still taken out there."""
    wordy = "/".join(["Quarterly", "ReportHandler", "MainScreenTurnOn", "Abc"])  # passes the shape rule on purpose
    assert anchors.without_bare_secrets(wordy) == wordy
    for line in (f"api_key={wordy}", f"token: {wordy}", f"Authorization: Bearer {wordy}", f"SERVICE_SECRET={wordy}"):
        assert "MainScreenTurnOn" not in loop_adapter.redact(line), line


#: Paths with a `/` or `+` and pieces that look a little like base64: a CamelCase acronym, a version, a hash, a package store's `+`, a temp dir, a long generated name. They are anchors and stay.
_PATHS_THAT_STAY = ("src/lib/XMLHttpRequestHandler.ts", "node_modules/.pnpm/@babel+core@7.24.0/node_modules/@babel/core/lib/index.js", "docs/c++/CppCoreGuidelines.md",
                    "~/go/pkg/mod/google.golang.org/genproto@v0.0.0-20260319201613-d00831a3d3e7/googleapis/api/annotations",
                    "src/__generated__/GraphQLQueries+Types.ts", ".next/static/chunks/app/page-4f1c2a9b8d7e6f50.js", "frontend/src/surfaces/settings/ModelRolesPanel.tsx",
                    "gateway/internal/shell/writeoperands.go", "/Users/me/Library/Application/OpenAssistDev/Cache/IndexedDB", "tests/compaction/test_anchors.py",
                    "core/OAuth2Client/TokenRefresher.py", "deploy/k8s/base/HorizontalPodAutoscaler.yaml")


def test_paths_with_base64_looking_pieces_stay_readable():
    """A path whose own piece is random letters and digits in both cases (macOS's `/var/folders/7k/2h0sj8yd…/T/`) is taken out: by shape it is a key, the cost this rule accepts."""
    text = " and ".join(_PATHS_THAT_STAY)
    assert anchors.without_bare_secrets(text) == text


def test_every_path_in_this_repository_stays_readable():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    paths = [str(p.relative_to(root)) for top in ("core", "gateway", "frontend/src", "tests", "docs", "deploy", "security") for p in (root / top).rglob("*")
             if "node_modules" not in p.parts and "__pycache__" not in p.parts]
    assert len(paths) > 1_000
    changed = [p for p in paths if anchors.without_bare_secrets(p) != p]
    assert not changed, changed[:20]


#: Paths that end in pieces made of words around a short code: the code alone is under a fragment's length, so the run is a path, not a key, and stays whole.
_WORD_ENDED_PATHS = ("/usr/share/locale/de_DE/LC_MESSAGES/git.mo", "vendor/github.com/aws/aws-sdk-go-v2/service/s3/api_op_PutObject.go", "/usr/share/locale/cs_CZ/LC_CTYPE",
                     "/etc/ssl/certs/ISRG_Root_X1.pem")


def test_a_path_that_ends_in_words_stays_readable():
    for path in _WORD_ENDED_PATHS:
        assert anchors.without_bare_secrets(path) == path, path


def test_a_key_with_a_word_shaped_end_is_still_taken_out():
    """Peeling the word ends does not let a key through: the bounds of `_KEY_BOUNDS` still hold, and a key that sits between words in a path is taken out with the words kept."""
    keys = _base64_keys(44, 200)
    texts = [f"/srv/data/{k}/PutObject" for k in keys]
    assert len([k for k, t in zip(keys, texts, strict=True) if _leaks(k, anchors.without_bare_secrets(t))]) <= 1
    assert all(anchors.without_bare_secrets(t).endswith("/PutObject") for t in texts if "[removed]" in anchors.without_bare_secrets(t))


def test_a_key_whose_tail_is_plain_lower_case_is_taken_out_whole():
    """Peeling plain pieces off a key's end can leave less than a fragment; a peeled piece that switches between letters and digits like random text sends the whole run to be judged."""
    assert "n5q6agve8y2" not in anchors.without_bare_secrets("the key is YgEms8/r/n5q6agve8y2 for the export")
    assert anchors.without_bare_secrets("/opt/homebrew/Cellar/openssl@3/3.6.3/share/man/man3/BIO_set_fp.3ssl").endswith("BIO_set_fp.3ssl")


@pytest.mark.parametrize(("length", "bound"), [(20, 12), (24, 3), (32, 1)])
def test_a_short_key_between_words_in_a_path_is_taken_out(length, bound):
    """A word piece after a short key (`/PutObject`) made the plain middle read as a path."""
    keys = _base64_keys(length)
    assert len([k for k in keys if _leaks(k, anchors.without_bare_secrets(f"/srv/data/{k}/PutObject"))]) <= bound


def test_a_key_whose_end_piece_reads_as_a_word_is_taken_out():
    """Peeling `SYYTKUK+` as a word left 8 characters, under a fragment, and the run was kept whole."""
    assert anchors.without_bare_secrets("the key is git/1tFWwzfS/SYYTKUK+ for the export") == "the key is git/[removed] for the export"


#: Paths whose pieces sit next to the path rules (a short code between names, an acronym, a digit inside a name, a locale): each stays whole.
_PLAIN_PATHS = ("/System/Library/Frameworks/IOBluetoothUI.framework/Versions/A/Resources/AirPods.png",
                "/usr/share/ri/2.6.0/system/OpenSSL/X509/Extension", "/usr/share/ri/2.6.0/system/Digest/SHA1/cdesc-SHA1.ri",
                "/usr/share/ri/2.6.0/system/Net/POP3/new-c.ri", "/usr/share/ri/2.6.0/system/Exception2MessageMapper/E2MM/cdesc-E2MM.ri",
                "/opt/homebrew/lib/node_modules/npm/node_modules/qrcode-terminal/vendor/QRCode/QR8bitByte.js",
                "/opt/homebrew/Cellar/libx11/1.8.13/share/X11/locale/zh_TW/Compose", "/opt/homebrew/Cellar/libx11/1.8.13/share/X11/locale/koi8-r/Compose",
                "/opt/homebrew/lib/python3.14/test/decimaltestdata/ddToIntegral.decTest", "/srv/data/reports/2026/PutObject", "/srv/app/src/AuthTokenRefresher/OAuth2Client",
                "s3://backups/nightly/PostgresDump/WAL", "frontend/src/surfaces/settings/ModelRolesPanel.tsx", "/var/lib/docker/overlay2/l/ABCDEFGHIJKLMNOP")


def test_plain_paths_near_the_short_key_rules_stay_readable():
    for path in _PLAIN_PATHS:
        assert anchors.without_bare_secrets(path) == path, path


#: `secrets.token_urlsafe(16)` values with no digit in them: each passed `without_bare_secrets` whole, as did one token in twenty-four.
_DIGIT_FREE_TOKENS = ("wClEPVEPAtCfuNsxoUmZgQ", "bMQlmrIZ_HV-KBkkqvwxzQ", "PQSWUTwiUIkejWqZndClpw")


@pytest.mark.parametrize("token", _DIGIT_FREE_TOKENS)
def test_a_bare_token_with_no_digit_is_taken_out(token):
    assert anchors.without_bare_secrets(f"retry with {token} please") == "retry with [removed] please"


def test_most_digit_free_tokens_are_taken_out_and_names_of_short_words_stay():
    import random

    rng, alphabet = random.Random(3090), "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
    tokens = ["".join(rng.choice(alphabet) for _ in range(22)) for _ in range(2_000)]
    kept = sum(token in anchors.without_bare_secrets(token) for token in tokens)
    assert kept < 2_000 * 0.25, f"{kept} of 2,000 digit-free 22-character tokens kept whole"
    for name in ("TestABindingStaysForAsLongAsItsTraceIsAskedAbout", "XMLHttpRequestHandler", "getUserAccountSettings", "OPENASSIST_CELL_TOKEN"):
        assert anchors.without_bare_secrets(name) == name
