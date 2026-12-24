"""The tests run the installed command, because schedulers depend on its exit codes and output."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest


def run(*args, code=0):
    command = [sys.executable, "-m", "backuppilot.cli.app", *map(str, args)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == code, result.stdout + result.stderr
    return result.stdout


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_text("alpha")
    (root / "sub" / "b.txt").write_text("beta")
    (root / "sub" / "b.txt").chmod(0o640)
    return root


@pytest.fixture
def repo(tmp_path, source):
    path = tmp_path / "repo"
    run("init", "--repo", path, "--source", source, "--compression", "gzip")
    run("backup", "--repo", path)
    return path


def objects(repo):
    return [path for path in (repo / "objects").rglob("*") if path.is_file()]


def latest(repo):
    return json.loads(run("snapshots", "--repo", repo, "--json"))[-1]["id"]


def test_restore_returns_the_same_files(repo, tmp_path):
    target = tmp_path / "restored"
    run("restore", "--repo", repo, latest(repo), "--destination", target)
    assert (target / "a.txt").read_text() == "alpha"
    assert (target / "sub" / "b.txt").read_text() == "beta"
    assert (target / "sub" / "b.txt").stat().st_mode & 0o777 == 0o640


def test_restore_keeps_directory_time_and_mode(repo, source, tmp_path):
    os.utime(source / "sub", (1_000_000_000, 1_000_000_000))
    (source / "sub").chmod(0o555)
    run("backup", "--repo", repo)
    target = tmp_path / "restored"
    run("restore", "--repo", repo, latest(repo), "--destination", target)
    info = (target / "sub").stat()
    (source / "sub").chmod(0o755)
    (target / "sub").chmod(0o755)
    assert (int(info.st_mtime), info.st_mode & 0o777) == (1_000_000_000, 0o555)


def test_verify_fails_on_a_damaged_object(repo):
    run("verify", "--repo", repo)
    objects(repo)[0].write_bytes(b"damaged")
    run("verify", "--repo", repo, code=6)


def test_the_next_backup_replaces_a_lost_object(repo):
    objects(repo)[0].unlink()
    run("verify", "--repo", repo, code=6)
    run("backup", "--repo", repo)
    run("verify", "--repo", repo)


def test_drill_passes_and_reports_as_json(repo):
    report = json.loads(run("drill", "--repo", repo, "--json"))
    assert (report["ok"], report["files"], report["problems"]) == (True, 2, [])


def test_drill_fails_when_the_backup_is_damaged_or_old(repo):
    time.sleep(1.1)
    assert "older than" in run("drill", "--repo", repo, "--max-age-hours", "0", code=6)
    objects(repo)[0].write_bytes(b"damaged")
    run("drill", "--repo", repo, code=1)


def test_gc_and_prune_wait_for_a_running_backup(repo):
    lock = {"pid": os.getpid(), "created_at": "2099-01-01T00:00:00Z"}
    (repo / "repo.lock").write_text(json.dumps(lock))
    run("gc", "--repo", repo, "--yes", code=5)
    run("prune", "--repo", repo, "--keep-last", "1", "--yes", code=5)


def test_prune_and_gc_keep_the_latest_snapshot_restorable(repo, source):
    (source / "a.txt").write_text("changed")
    time.sleep(1.1)
    run("backup", "--repo", repo)
    before = len(objects(repo))
    run("prune", "--repo", repo, "--keep-last", "1", "--yes")
    run("gc", "--repo", repo, "--yes")
    assert len(objects(repo)) == before - 1
    run("drill", "--repo", repo)


def test_json_with_long_paths_is_valid(repo, source):
    (source / ("long name " * 20)).write_text("x")
    time.sleep(1.1)
    run("backup", "--repo", repo)
    json.loads(run("show", "--repo", repo, latest(repo), "--files", "--json"))


def test_sigterm_releases_the_lock(repo, source):
    with (source / "big.bin").open("wb") as handle:
        handle.truncate(3_000_000_000)
    process = subprocess.Popen(
        [sys.executable, "-m", "backuppilot.cli.app", "backup", "--repo", str(repo)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    lock = Path(repo / "repo.lock")
    deadline = time.monotonic() + 10
    while not lock.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    process.send_signal(signal.SIGTERM)
    assert process.wait(10) == 130
    assert not lock.exists()
