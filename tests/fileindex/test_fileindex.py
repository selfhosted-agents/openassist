"""The file index (`core/fileindex`): what is never indexed, how the Files plugin's answers are read."""

from __future__ import annotations

import json
from collections.abc import Sequence

import pytest

from core.fileindex.adapters.store import SqliteIndex
from core.fileindex.app import overview, scan, search
from core.fileindex.domain import exclude, parse
from core.fileindex.domain.model import Folder, Kind, kind_of
from core.fileindex.ports import Listing, Reading

DOCS = Folder("filesystem", "/mnt/docs", "/Users/me/Documents", "ro")
DAY = 24 * 3600 * 1000


def file_(name: str) -> dict:
    return {"name": name, "type": "file"}


def directory(name: str, *children: dict) -> dict:
    return {"name": name, "type": "directory", "children": list(children)}


class Plugin:
    """The Files plugin as the index calls it."""

    def __init__(self, tree: list[dict], texts: dict[str, str | None] | None = None) -> None:
        self.tree_nodes, self.texts, self.off = tree, texts or {}, {}
        self.listed: list[str] = []
        self.read_calls: list[list[str]] = []
        self.fail_reads = False

    def standing(self, tool: str) -> str:
        return self.off.get(tool, "")

    def tree(self, room_path: str, patterns: Sequence[str]) -> Listing:
        self.listed.append(room_path)
        files, says = parse.tree({"text": json.dumps(self.tree_nodes)}, tuple(patterns))
        return Listing(None, says) if says else Listing(tuple(files))

    def read(self, paths: Sequence[str]) -> Reading:
        self.read_calls.append(list(paths))
        if self.fail_reads:
            return Reading(None, "answer over the cap")
        return Reading({p: self.texts.get(p[len(DOCS.room_path) + 1:]) for p in paths})


class Given:
    def __init__(self, *folders: Folder) -> None:
        self.folders = folders

    def given(self, plugin: str) -> tuple[Folder, ...]:
        return self.folders


@pytest.fixture
def index(tmp_path):
    return SqliteIndex(tmp_path / "fileindex.db")


def secret(line: str) -> bool:
    return parse.labelled(line)


def run(plugin, index, now, folders=None):
    return scan.step("filesystem", folders or Given(DOCS), plugin, index, secret, now)


@pytest.mark.parametrize("rel,hit", [("node_modules/x/y.js", True), ("a/b/.git/config", True), ("keys/site.KEY", True), (".env", True), (".env.local", True), ("Documents/Private/a.md", True),
                                     ("notes/a.md", False), ("envelope.md", False), ("keyboard.md", False), ("a/privateer.md", False)])
def test_a_shipped_pattern_covers_a_name_at_any_depth_and_everything_under_a_folder_it_names(rel, hit):
    assert exclude.excluded(rel, exclude.DEFAULTS) is hit


@pytest.mark.parametrize("rel,hit", [
    # a cloud service account's key file, a credentials file or folder, and anything the owner's tools call a secret
    ("service-account.json", True), ("keys/service-account-prod.json", True), ("Infra/SERVICE-ACCOUNT-key.JSON", True),
    ("aws/credentials", True), ("credentials.json", True), ("a/credentials/old/token.txt", True), ("notes/credentials-howto.md", True),
    ("vault/db.secret", True), ("app/API.SECRET", True),
    # the names that only look like them
    ("service-accounts.md", False), ("service-account.md", False), ("notes/my-credentials.md", False), ("secrets-of-sourdough.md", False),
    ("notes/secret.md", False), ("a/b.secrets.md", False)])
def test_the_shipped_patterns_keep_service_account_keys_credentials_and_secret_files_out_of_the_index(rel, hit):
    assert exclude.excluded(rel, exclude.DEFAULTS) is hit
    # and a pattern the owner adds can never take one away: the shipped list is a floor, whatever the stored patterns say
    assert exclude.excluded(rel, [*exclude.DEFAULTS, "*.bak"]) is hit


def test_the_new_shipped_patterns_are_ones_the_owner_could_not_have_added_to_loosen():
    assert {"service-account*.json", "credentials*", "*.secret"} <= set(exclude.DEFAULTS)
    assert all(exclude.refusal(pattern) == "" for pattern in exclude.DEFAULTS), "each shipped pattern is itself a valid pattern"


def test_a_pattern_with_a_slash_is_a_path_from_the_top_and_matches_what_is_under_it():
    assert exclude.excluded("recipes/2025/a.pdf", ["recipes/*"]) and not exclude.excluded("old/recipes/a.pdf", ["recipes/*"])
    assert exclude.excluded("Recipes/a.pdf", ["recipes"]), "case is not told apart, as on a Mac disk"


@pytest.mark.parametrize("pattern", ["", " x", "x ", "/etc", "../x", "a/../b", "*", "**", "a[1]", "a\\b", "x" * 121, "a\nb"])
def test_a_pattern_that_is_not_a_name_or_a_path_from_the_top_is_refused_in_words(pattern):
    assert exclude.refusal(pattern)


def test_an_ordinary_pattern_is_not_refused():
    assert exclude.refusal("*.bak") == "" and exclude.refusal("Documents/Old") == ""


def test_a_tree_gives_the_files_not_under_an_excluded_name_and_ignores_names_that_are_not_names():
    tree = [file_("a.md"), directory("sub", file_("b.pdf"), directory("node_modules", file_("x.js"))), file_("k.pem"), {"name": "a/b", "type": "file"}, {"name": "..", "type": "file"}, 7]
    files, says = parse.tree({"text": json.dumps(tree)}, exclude.DEFAULTS)
    assert (files, says) == (["a.md", "sub/b.pdf"], "")


def test_a_tree_also_reads_when_the_server_sends_it_as_structured_content():
    assert parse.tree({"content": json.dumps([file_("a.md")])}, ())[0] == ["a.md"]


@pytest.mark.parametrize("data", [{"text": "not json"}, {"text": "{}"}, {}, {"other": 1}])
def test_a_listing_that_is_not_a_list_is_a_failure_in_words_and_never_an_empty_folder(data):
    files, says = parse.tree(data, ())
    assert files == [] and says


def test_a_tree_deeper_than_the_bound_or_wider_than_it_is_a_failure_never_a_shorter_list(monkeypatch):
    deep: dict = file_("leaf.md")
    for i in range(parse.MAX_DEPTH + 2):
        deep = directory(f"d{i}", deep)
    assert "deeper" in parse.tree({"text": json.dumps([deep])}, ())[1]
    monkeypatch.setattr(parse, "MAX_FILES", 3)
    assert "more than" in parse.tree({"text": json.dumps([file_(f"{i}.md") for i in range(4)])}, ())[1]


def test_each_files_text_is_found_by_its_path_so_a_rule_inside_one_does_not_end_it():
    out = "/m/a.md:\nhello\n---\nworld\n\n---\n/m/b.md: Error - denied\n---\n/m/c.md:\nzzz\n"
    assert parse.texts(out, ["/m/a.md", "/m/b.md", "/m/c.md", "/m/d.md"]) == {"/m/a.md": "hello\n---\nworld", "/m/b.md": None, "/m/c.md": "zzz", "/m/d.md": None}


def test_a_line_that_names_a_secret_is_not_kept_and_the_text_is_cut_on_a_line(monkeypatch):
    text = "The router is on the second shelf\npassword: hunter2\nThe api key is abc123\nBackups run at night"
    assert parse.kept(text, secret) == "The router is on the second shelf\nBackups run at night"
    monkeypatch.setattr(parse, "MAX_TEXT", 30)
    assert parse.kept("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\nbbbbbbbbbb", secret) == ""
    assert parse.kept("aaaaaaaaaa\nbbbbbbbbbb\ncccccccccc\ndddd", secret) == "aaaaaaaaaa\nbbbbbbbbbb"


@pytest.mark.parametrize("line", ['"api_key": "abc123def",', '"token": "abcd1234"', '"private_key": "-----BEGIN PRIVATE KEY-----\\nMIIE"', "'password': 'hunter2'",
                                  '"client_secret" = "x1y2z3"', '"access_token": "abcd"', '"api-key": "abc"', "`token`: abcd"])
def test_a_json_or_yaml_key_line_that_gives_a_secret_is_not_kept(line):
    """The closing quote of a JSON key stood between the word and its colon, so `"api_key": "x"` was kept and drawn in a search excerpt."""
    from core.jobs.fileindex import is_secret

    assert parse.labelled(line) and is_secret(line)
    text = f"Service account for the backup job\n{line}\nRuns at night"
    assert parse.kept(text, is_secret) == "Service account for the backup job\nRuns at night"


@pytest.mark.parametrize("line", ['"tokenizer": "bert-base"', '"description": "a token of thanks"', '"pin_count": 3', "the password policy is on page two"])
def test_a_line_that_only_mentions_the_word_is_still_kept(line):
    assert not parse.labelled(line)


def test_a_file_is_text_by_its_name_and_a_pdf_an_image_and_an_office_file_are_listed_only():
    assert [kind_of(n) for n in ("a.md", "b.TXT", "c.pdf", "d.PNG", "e.docx", "Makefile", ".env", "f.unknown")] == [
        Kind.MARKDOWN, Kind.TEXT, Kind.PDF, Kind.IMAGE, Kind.OFFICE, Kind.OTHER, Kind.OTHER, Kind.OTHER]


TREE = [file_("warranty-notes.md"), file_("scan.pdf"), file_("photo.png"), directory("homelab", file_("backups.md"), directory("node_modules", file_("x.md")))]
TEXTS = {"warranty-notes.md": "The warranty expires in March 2027", "homelab/backups.md": "Backups run at 02:40 on nas01\npassword: hunter2"}


def test_the_first_step_lists_the_folder_and_counts_its_files_before_one_is_read(index):
    plugin = Plugin(TREE, TEXTS)
    assert run(plugin, index, 1000) == "/Users/me/Documents: 4 files listed"
    assert plugin.read_calls == []
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert (page["files"], page["done"]) == (4, 2), "a PDF and an image are listed by name, so only the two notes wait"
    assert page["folders"][0]["state"] == "indexing" and page["folders"][0]["percent"] == 50


def test_the_next_step_reads_the_text_files_and_the_page_fills(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    assert run(plugin, index, 2000) == "2 of 2 files read"
    assert plugin.read_calls == [["/mnt/docs/homelab/backups.md", "/mnt/docs/warranty-notes.md"]]
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert page["folders"][0]["state"] == "indexed" and page["percent"] == 100 and page["indexing"] is False
    assert run(plugin, index, 3000) is None, "nothing left until a day has passed"


def test_a_secret_line_reaches_the_index_in_no_form(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    run(plugin, index, 2000)
    assert search.find("filesystem", "hunter2 password", index, 4, 4)["hits"] == []
    assert search.find("filesystem", "backups nas01", index, 4, 4)["hits"][0]["excerpt"].count("password") == 0


def test_the_files_types_are_counted_from_what_was_listed(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    types = overview.view("filesystem", Given(DOCS), plugin, index)["types"]
    assert {t["label"]: t["count"] for t in types} == {"PDF": 1, "Markdown": 2, "Images": 1}


def test_a_folder_whose_tool_is_not_at_allow_is_not_called_and_says_so(index):
    plugin = Plugin(TREE, TEXTS)
    plugin.off = {"directory_tree": "directory_tree is set to Ask, and nobody is there to tap."}
    assert run(plugin, index, 1000) is None and plugin.listed == []
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert page["folders"][0]["state"] == "blocked" and "Ask" in page["folders"][0]["says"]
    assert page["attention"][0]["kind"] == "tool" and page["indexing"] is False
    plugin.off = {}
    assert run(plugin, index, 1000 + scan.OFF_RETRY_MS + 1) == "/Users/me/Documents: 4 files listed"


def test_a_listing_that_failed_is_said_and_tried_again_later_not_taken_for_an_empty_folder(index):
    plugin = Plugin(TREE, TEXTS)
    plugin.tree = lambda room_path, patterns: Listing(None, "answer over the cap")        # type: ignore[method-assign]
    assert "not listed" in (run(plugin, index, 1000) or "")
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert page["folders"][0]["state"] == "failed" and page["folders"][0]["files"] == 0 and page["folders"][0]["percent"] is None
    assert any(item["kind"] == "folder" for item in page["attention"])
    soon, later = 1000 + scan.RETRY_MS - 1, 1000 + scan.RETRY_MS + 1
    assert index.due_tree("filesystem", soon - scan.TREE_MS) is None and index.due_tree("filesystem", later - scan.TREE_MS) is not None


def test_a_batch_that_fails_is_read_in_smaller_batches_then_file_by_file_and_a_file_that_fails_alone_is_skipped_with_a_reason(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    plugin.fail_reads = True
    run(plugin, index, 2000)
    assert len(plugin.read_calls[-1]) == 2
    run(plugin, index, 3000)
    assert len(plugin.read_calls[-1]) == 2, "both fit in one smaller batch"
    run(plugin, index, 4000)
    assert len(plugin.read_calls[-1]) == 1, "the next read is of one file"
    run(plugin, index, 5000)
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert [a["kind"] for a in page["attention"]].count("file") == 2 and "answer over the cap" in page["attention"][-1]["says"]
    assert {a["cause"] for a in page["attention"]} == {"unreadable"}
    assert run(plugin, index, 6000) is None, "a skipped file is not tried again"


#: What a read whose answer was over the bridge's size limit leaves on a file (as it was recorded before the broker said it plainly).
FLOODED = ("read_multiple_files on filesystem did not answer: the connector sent more than it may, so its room was stopped. "
           "The room was let go: call it again to start a fresh one")


class _Floods(Plugin):
    """A read that holds `big.md` ends the bridge session (`flood`): the whole batch's answer is lost, as one oversized file costs it."""

    def read(self, paths: Sequence[str]) -> Reading:
        if any(p.endswith("/big.md") for p in paths):
            self.read_calls.append(list(paths))
            return Reading(None, FLOODED)
        return super().read(paths)


def test_one_oversized_file_is_skipped_with_a_note_and_the_rest_of_its_batch_indexes_in_a_few_reads(index):
    names = [f"note-{i:02}.md" for i in range(scan.BATCH - 1)] + ["big.md"]
    plugin = _Floods([file_(n) for n in names], {n: f"text of {n}" for n in names})
    run(plugin, index, 1000)
    for step in range(2, 40):
        if run(plugin, index, step * 1000) is None:
            break
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert page["done"] == scan.BATCH and [(a["says"], a["cause"]) for a in page["attention"] if a["kind"] == "file"] == [(overview.TOO_LARGE, "too_large")]
    assert len(search.find("filesystem", "text", index, 40, 40)["hits"]) >= 1
    floods = [call for call in plugin.read_calls if any(p.endswith("/big.md") for p in call)]
    assert len(floods) == 3 and len(plugin.read_calls) <= 12, "a batch, a small batch, then the file alone: not one read per file for the whole batch"


def test_a_file_is_read_again_after_a_day_and_an_edit_shows_in_recently_changed_but_the_first_listing_does_not(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    run(plugin, index, 2000)
    assert overview.view("filesystem", Given(DOCS), plugin, index)["recent"] == []
    plugin.texts = {**TEXTS, "warranty-notes.md": "The warranty expires in June 2028"}
    later = 2000 + DAY + 1
    assert run(plugin, index, later) == "/Users/me/Documents: 4 files listed", "a day on, the folder is listed again first"
    assert run(plugin, index, later) == "2 of 2 files read"
    recent = overview.view("filesystem", Given(DOCS), plugin, index)["recent"]
    assert [(r["path"], r["what"]) for r in recent] == [("/Users/me/Documents/warranty-notes.md", "changed")]


def test_a_file_that_appears_later_is_new_and_one_that_goes_is_forgotten(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    run(plugin, index, 2000)
    plugin.tree_nodes = [*TREE[1:], file_("meeting.md")]
    run(plugin, index, 1000 + scan.TREE_MS + 1)
    page = overview.view("filesystem", Given(DOCS), plugin, index)
    assert page["files"] == 4 and [(r["path"], r["what"]) for r in page["recent"]] == [("/Users/me/Documents/meeting.md", "new")]
    assert search.find("filesystem", "warranty", index, 4, 4)["hits"] == []


def test_a_folder_the_owner_took_away_is_forgotten_with_its_files(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    assert run(plugin, index, 2000, Given()) is None
    assert overview.view("filesystem", Given(), plugin, index)["folders"] == []
    assert index.search("filesystem", ["warranty"], 5) == []


def test_the_owners_patterns_are_kept_and_every_folder_is_listed_again(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    index.set_own_patterns(["*.png", "homelab"])
    assert index.own_patterns() == ["*.png", "homelab"]
    assert run(plugin, index, 1100) == "/Users/me/Documents: 2 files listed"
    assert overview.view("filesystem", Given(DOCS), plugin, index)["never"]["own"] == ["*.png", "homelab"]


def test_a_new_pattern_is_honoured_while_a_folders_listing_keeps_failing(index):
    """A folder grown past its bound fails every listing."""
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    run(plugin, index, 2000)
    assert search.find("filesystem", "backups nas01", index, 4, 4)["hits"], "the control: the file is there before the pattern"

    plugin.tree = lambda room_path, patterns: Listing(None, "the folder holds more than 50,000 files")        # type: ignore[method-assign]
    index.set_own_patterns(["homelab"])
    plugin.read_calls.clear()

    assert search.find("filesystem", "backups nas01", index, 4, 4)["hits"] == [], "an excluded file is not searchable the moment the pattern is set"
    assert [one.path for one in index.pending("filesystem", 10**12, 20)] == ["/mnt/docs/warranty-notes.md"], "nor read again, even past the day it is due"
    now = 2000
    for _ in range(3):
        now += DAY + 1
        said = run(plugin, index, now)
        assert said is None or "not listed" in said or "files read" in said
        run(plugin, index, now + 1)
    assert not any("homelab" in path for call in plugin.read_calls for path in call), "an excluded file was read after the pattern"
    assert search.find("filesystem", "backups nas01", index, 4, 4)["hits"] == []
    assert search.find("filesystem", "warranty", index, 4, 4)["hits"], "what the pattern does not cover is untouched"


@pytest.fixture
def filled(index):
    plugin = Plugin(TREE, TEXTS)
    run(plugin, index, 1000)
    run(plugin, index, 2000)
    return index


def test_a_question_is_its_words_without_the_small_ones():
    assert search.words("When does my warranty expire?") == ["warranty", "expire"]
    assert search.words("   ?? ") == []


def test_a_search_finds_the_file_the_words_are_in_with_the_text_around_them(filled):
    found = search.find("filesystem", "When does my warranty expire in March?", filled, 4, 4)
    assert found["partial"] is False and found["words"] == ["warranty", "expire", "march"]
    (hit,) = found["hits"]
    assert hit["path"] == "/Users/me/Documents/warranty-notes.md" and "warranty expires in March" in hit["excerpt"]
    assert "\n" not in hit["excerpt"]


def test_a_search_finds_a_pdf_by_its_name_and_says_no_text_of_it_was_read(filled):
    (hit,) = search.find("filesystem", "scan", filled, 4, 4)["hits"]
    assert (hit["name"], hit["kind"], hit["excerpt"]) == ("scan.pdf", "pdf", "")


def test_every_word_must_match_and_when_none_file_does_any_word_may(filled):
    assert {h["name"] for h in search.find("filesystem", "warranty backups", filled, 4, 4)["hits"]} == {"backups.md", "warranty-notes.md"}
    assert [h["name"] for h in search.find("filesystem", "warranty march", filled, 4, 4)["hits"]] == ["warranty-notes.md"]
    assert search.find("filesystem", "zebra", filled, 4, 4)["hits"] == []
    assert search.find("filesystem", "", filled, 4, 4)["hits"] == []


def test_a_search_says_when_the_index_is_still_being_filled(filled):
    assert search.find("filesystem", "warranty", filled, 2, 4)["partial"] is True


@pytest.mark.parametrize("question", ['"; DROP TABLE docs; --', "warranty NEAR(a b)", "pass* OR *", "a:b ^c {d}"])
def test_a_question_cannot_reach_the_full_text_syntax(filled, question):
    search.find("filesystem", question, filled, 4, 4)
