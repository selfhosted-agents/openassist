"""The owner's check of a folder before a plugin is given it (`core/plugins/app/foldercheck.py`)."""

from __future__ import annotations

import pytest

from core.plugins.app import foldercheck
from core.plugins.ports import FolderList, FolderRefused, Unavailable

HERE = FolderList("/srv/docs", "/home", ("a", "b"), False, True, False)


def lister(answer):
    asked: list[str] = []

    def list_(path):
        asked.append(path)
        if isinstance(answer, Exception):
            raise answer
        return answer

    list_.asked = asked
    return list_


@pytest.mark.parametrize("path,says", [
    ("", "Type the full path of a folder, starting with /."),
    ("   ", "Type the full path of a folder, starting with /."),
    ("docs/reports", "docs/reports is not a full path. Start it with /, as in /home/you/Documents."),
    ("~/Documents", "~/Documents is not a full path. Start it with /, as in /home/you/Documents."),
    ("/srv/../etc", "Leave out . and .. and write the whole path."),
    ("/srv/./docs", "Leave out . and .. and write the whole path."),
    ("/srv/do\ncs", "A folder's path has no line break or other control character in it."),
])
def test_a_path_that_is_not_a_full_clean_path_is_refused_in_plain_words_without_asking_the_broker(path, says):
    asked = lister(HERE)
    got = foldercheck.check(path, asked)
    assert (got.ok, got.says, got.looked) == (False, says, False) and asked.asked == []


@pytest.mark.parametrize("path", ["/", "//", "/etc", "/etc/ssh", "/usr", "/usr/local/share", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/dev", "/proc/1", "/sys", "/run",
                                  "/System", "/System/Library", "/Library", "/Applications", "/root", "/tmp", "/ETC", "/Etc/ssh", "/etc/", "//etc//ssh",
                                  "/private/tmp", "/private/tmp/x", "/private/var", "/private/var/folders/ab", "/Private/Var", "/cores"])
def test_the_disk_and_the_places_the_system_keeps_are_refused_whatever_their_spelling(path):
    asked = lister(HERE)
    got = foldercheck.check(path, asked)
    assert got.ok is False and got.looked is False and asked.asked == [] and got.code in ("whole_disk", "system_folder")
    assert "connector" in got.says


@pytest.mark.parametrize("path", ["/home", "/home/", "/home/alice", "/Users", "/Users/alice", "/Users/alice/"])
def test_a_whole_home_folder_is_refused_and_a_folder_inside_it_is_not(path):
    got = foldercheck.check(path, lister(HERE))
    assert got.ok is False and got.code == "home_folder" and "Documents" in got.says


@pytest.mark.parametrize("path", ["/home/alice/Documents", "/Users/alice/code/x", "/srv/docs", "/mnt/data/reports", "/var/www/site", "/opt/notes"])
def test_a_folder_that_passes_the_spelling_is_asked_of_the_broker_and_its_yes_is_the_answer(path):
    asked = lister(HERE)
    got = foldercheck.check(path, asked)
    assert (got.ok, got.says, got.code, got.looked) == (True, "", "", True) and asked.asked == [path]


def test_the_path_is_asked_in_the_form_the_owner_typed_less_a_trailing_slash_and_doubled_slashes():
    asked = lister(HERE)
    foldercheck.check("/srv//docs/", asked)
    assert asked.asked == ["/srv/docs"]


def test_a_folder_the_broker_refuses_is_its_sentence_and_code():
    got = foldercheck.check("/srv/docs", lister(FolderRefused("mount_home_private", "/srv/docs is where a program keeps its own state")))
    assert (got.ok, got.code, got.says, got.looked) == (False, "mount_home_private", "/srv/docs is where a program keeps its own state", True)


def test_a_folder_that_is_not_there_says_so_and_not_the_brokers_wording():
    got = foldercheck.check("/srv/docs", lister(FolderRefused("mount_unreadable", "'/srv/docs' could not be read, so no folder of it is offered")))
    assert (got.ok, got.code, got.looked) == (False, "not_found", True)
    assert got.says == "/srv/docs is not a folder on this computer, or it cannot be read."


def test_a_folder_the_picker_only_walks_through_is_not_one_a_plugin_is_given():
    got = foldercheck.check("/srv/docs", lister(FolderList("/srv/docs", "/srv/docs", (), False, False, False)))
    assert got.ok is False and got.code == "walk_through" and got.looked is True


def test_a_broker_that_cannot_be_asked_is_not_a_yes_and_not_a_no_the_spelling_passed_and_the_start_will_say():
    got = foldercheck.check("/srv/docs", lister(Unavailable("the rooms broker could not be reached")))
    assert (got.ok, got.looked, got.code) == (True, False, "unchecked")
    assert "could not look" in got.says
