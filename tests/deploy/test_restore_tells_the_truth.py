"""`deploy/restore.sh` says which step failed, rebuilds the index whenever the files came back, and prints its phases.

It runs for real against the fake `docker` of test_restore_parks.py, here made to fail the extraction, the start or the reindex. Issue #140: a restore that had
written everything back ended "the extraction failed" because the start was slow, and never rebuilt the index."""

from __future__ import annotations

from tests.deploy.test_restore_parks import _restore, _volume

NOTE = {"memory/notes/alice.md": b"Alice likes tea"}
REINDEX = "compose exec -T console openassist memory reindex"
PS = "agent|running|healthy|0\nvault|running|unhealthy|0\nvolume-init-state|exited||0\nsentinel|exited||1\nconsole|running||0\n"
#: The doctor's rule (deploy/doctor.py, check_containers): anything not running is named, a one-shot `volume-init-*` only when it exited non-zero.
PS_STOPPED = ("vault|running|unhealthy|0\nconsole|exited||0\nrooms|created||0\nrunner|dead||137\nedge|paused||0\nagent|running|starting|0\n"
              "sentinel|running|healthy|0\nvolume-init-state|exited||0\nvolume-init-hops|exited||2\nvolume-init-uids|created||0\n")


def test_a_restore_that_works_prints_its_phases_in_order_and_says_the_start_takes_minutes(tmp_path):
    _volume(tmp_path, "memory")
    done, log = _restore(tmp_path, NOTE)
    assert done.returncode == 0, done.stderr
    phases = [line for line in done.stdout.splitlines() if line.startswith("restore: [")]
    assert [p.split("] ")[1].split(" ")[0] for p in phases] == ["checking", "stopping", "extracting", "starting", "rebuilding"], phases
    assert [p[len("restore: ["):][0] for p in phases] == list("12345")
    assert "several minutes" in phases[3]
    assert "failed" not in done.stderr and "extraction" not in done.stderr
    assert log.index("compose up -d --remove-orphans --wait") < log.index(REINDEX)


def test_the_closing_words_say_a_changed_file_went_back_and_only_a_new_one_stayed(tmp_path):
    """Issue #213: a fact saved since the backup is a line added to the day's note, and the whole note is replaced."""
    (_volume(tmp_path, "memory") / "notes").mkdir()
    notes = tmp_path / "v" / "memory" / "notes"
    (notes / "alice.md").write_text("Alice likes tea\nAlice moved house\n")
    (notes / "bob.md").write_text("new since\n")
    done, _ = _restore(tmp_path, NOTE)
    assert done.returncode == 0, done.stderr
    assert (notes / "alice.md").read_bytes() == b"Alice likes tea" and (notes / "bob.md").read_text() == "new since\n"
    said = " ".join(line.removeprefix("restore: ") for line in done.stdout.splitlines())
    assert "A file made since is still there; one changed since went back, and the lines added to it are gone" in said
    assert "Anything added since" not in said


def test_a_failed_extraction_is_named_and_the_stack_comes_back_up(tmp_path):
    _volume(tmp_path, "memory")
    done, log = _restore(tmp_path, NOTE, fake_env={"FAKE_TAR_FAILS": "1"})
    assert done.returncode != 0
    assert "restore: the extraction failed; bringing the stack back up." in done.stderr
    assert "running it again with the same file is safe" in done.stderr
    assert log[-1] == "compose up -d --remove-orphans --wait", "the stack is brought back up whatever failed"
    assert REINDEX not in log, "nothing was put back, so there is nothing to index"


def test_a_slow_start_is_not_called_an_extraction_and_does_not_stop_the_reindex(tmp_path):
    """The exact failure of #140: every file written, `up --wait` times out on a service that is slow to be healthy."""
    _volume(tmp_path, "memory")
    done, log = _restore(tmp_path, NOTE, fake_env={"FAKE_UP_RC": "1", "FAKE_PS": PS})
    assert (tmp_path / "v" / "memory" / "notes" / "alice.md").read_bytes() == b"Alice likes tea"
    assert "the extraction failed" not in done.stderr and "the extraction failed" not in done.stdout
    assert "The extraction succeeded: the restored files are in place." in done.stderr
    assert REINDEX in log, "the index is rebuilt whenever the files came back, a slow service or not"
    assert log.count("compose up -d --remove-orphans --wait") == 1, "the failed start is not retried behind the owner's back"
    assert done.returncode == 1 and "the restore is not finished" in done.stderr


def test_a_failed_start_names_each_unhealthy_service_and_how_to_read_its_logs(tmp_path):
    _volume(tmp_path, "memory")
    done, _ = _restore(tmp_path, NOTE, fake_env={"FAKE_UP_RC": "1", "FAKE_PS": PS})
    assert "not healthy: vault. Why: docker compose -p p logs --tail 100 vault" in done.stderr
    assert "not healthy: sentinel. Why: docker compose -p p logs --tail 100 sentinel" in done.stderr
    for fine in ("agent", "console", "volume-init-state"):
        assert f"not healthy: {fine}." not in done.stderr, f"{fine} is healthy or finished cleanly"
    assert "docker compose -p p up -d --remove-orphans --wait" in done.stderr.splitlines()[-2]


def test_a_failed_start_that_names_no_service_still_says_how_to_find_out(tmp_path):
    _volume(tmp_path, "memory")
    done, _ = _restore(tmp_path, NOTE, fake_env={"FAKE_UP_RC": "1"})
    assert "docker compose -p p ps" in done.stderr and "docker compose -p p logs --tail 100 <service>" in done.stderr


def test_a_reindex_that_cannot_run_prints_the_exact_line_to_run(tmp_path):
    _volume(tmp_path, "memory")
    done, log = _restore(tmp_path, NOTE, fake_env={"FAKE_UP_RC": "1", "FAKE_EXEC_RC": "1"})
    assert REINDEX in log
    assert "restore:   docker compose -p p exec -T console openassist memory reindex\n" in done.stderr
    assert done.returncode == 1


def test_a_start_that_is_healthy_but_a_reindex_that_fails_is_not_reported_as_done(tmp_path):
    _volume(tmp_path, "memory")
    done, _ = _restore(tmp_path, NOTE, fake_env={"FAKE_EXEC_RC": "1"})
    assert done.returncode == 1 and "docker compose -p p exec -T console openassist memory reindex" in done.stderr
    assert "parks again at its next run" not in done.stdout, "the closing summary is for a restore that finished"


def test_a_failed_start_names_every_service_that_is_not_running_the_way_the_doctor_does(tmp_path):
    _volume(tmp_path, "memory")
    done, _ = _restore(tmp_path, NOTE, fake_env={"FAKE_UP_RC": "1", "FAKE_PS": PS_STOPPED})
    named = {line.split("not healthy: ")[1].split(".")[0] for line in done.stderr.splitlines() if "not healthy: " in line}
    assert named == {"vault", "console", "rooms", "runner", "edge", "agent", "volume-init-hops"}, named
    assert "volume-init-state" not in done.stderr and "volume-init-uids" not in done.stderr, "a one-shot that is meant to have exited is not sick"
    assert "sentinel" not in done.stderr


def test_a_step_that_fails_after_the_extraction_still_rebuilds_the_index_and_keeps_its_exit_status(tmp_path):
    """The notes are on disk once the extraction ends. A journal that cannot be settled or a park that cannot be emptied brings the stack back up, and
    the index is rebuilt there too: the restored notes are not left out of search."""
    for entry, step in (("python", "removing the old journals of the restored databases"), ("sh", "emptying the parked calls")):
        where = tmp_path / entry
        _volume(where, "memory")
        done, log = _restore(where, NOTE, fake_env={"FAKE_FAIL_ENTRY": entry})
        assert done.returncode != 0, "the failed step's status is the script's"
        assert f"restore: {step} failed; bringing the stack back up." in done.stderr
        assert "the extraction failed" not in done.stderr
        assert "restore: the extraction succeeded: the restored files are in place." in done.stderr
        assert log[-2:] == ["compose up -d --remove-orphans --wait", REINDEX], log
        assert (where / "v" / "memory" / "notes" / "alice.md").read_bytes() == b"Alice likes tea"


def test_a_step_that_fails_after_the_extraction_prints_the_reindex_line_when_it_cannot_run_it(tmp_path):
    _volume(tmp_path, "memory")
    done, _ = _restore(tmp_path, NOTE, fake_env={"FAKE_FAIL_ENTRY": "python", "FAKE_EXEC_RC": "1"})
    assert done.returncode != 0
    assert "restore:   docker compose -p p exec -T console openassist memory reindex\n" in done.stderr


def test_a_failed_extraction_does_not_try_the_reindex(tmp_path):
    _volume(tmp_path, "memory")
    done, log = _restore(tmp_path, NOTE, fake_env={"FAKE_TAR_FAILS": "1"})
    assert done.returncode != 0 and REINDEX not in log and "memory reindex" not in done.stderr
