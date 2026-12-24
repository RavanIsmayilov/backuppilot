# BackupPilot

BackupPilot is a command line backup tool for local files and folders. It is built around incremental snapshots: each backup records the current state of a source directory, stores only content that is not already present, and keeps enough metadata to restore a full snapshot or a smaller path later.

The project focuses on predictable local backups rather than cloud sync. It uses SQLite for metadata, SHA-256 for file identity, and a content-addressed object store for deduplication. Completed snapshots are treated as immutable records.

## Features

- Incremental backups for directories and single files
- Global deduplication by SHA-256 content hash
- SQLite metadata store with foreign keys and schema versioning
- Canonical snapshot manifests
- Optional gzip object compression
- Include and exclude patterns
- Maximum file size limits
- Dry-run support for backup, restore, prune, and garbage collection
- Terminal and JSON output modes
- Restore conflict modes: `never`, `replace`, `skip`, `rename`
- Snapshot-to-snapshot and snapshot-to-current diff
- Repository verification for database, manifests, objects, orphans, and temporary files
- Retention rules with preview before deletion
- Repository lock with stale lock inspection

## How It Works

During a backup, BackupPilot scans the source tree without following symlinks. Regular files are hashed with SHA-256. If an object with the same hash already exists, the file content is reused. If it is new, the object is written to a temporary file, flushed, and atomically moved into the object store before the snapshot metadata is committed.

Each snapshot stores relative paths only. File entries include type, size, mtime, permissions, hash, and symlink target where relevant. The snapshot manifest is written before the SQLite snapshot row is committed, so completed snapshots have both metadata and a manifest on disk.

```mermaid
flowchart LR
  scan[Scan source] --> hash[Hash files]
  hash --> compare[Compare previous snapshot]
  compare --> objects[Store missing objects]
  objects --> manifest[Write manifest]
  manifest --> commit[Commit snapshot metadata]
```

## Repository Structure

```text
backup-repo/
  metadata.sqlite3
  config.json
  repo.lock
  objects/
  manifests/
  tmp/
```

The repository should live outside the source directory. BackupPilot automatically skips a nested repository path when scanning, but keeping backup storage separate is easier to reason about and safer for day-to-day use.

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

Check the installed command:

```bash
backuppilot version
```

## Quick Start

Create a repository:

```bash
backuppilot init --repo examples/repo --source examples/sample-source --compression gzip
```

Create the first snapshot:

```bash
backuppilot backup --repo examples/repo --name first-backup
```

List snapshots:

```bash
backuppilot snapshots --repo examples/repo
```

Show snapshot details:

```bash
backuppilot show --repo examples/repo SNAPSHOT_ID --files
```

Restore a snapshot:

```bash
backuppilot restore --repo examples/repo SNAPSHOT_ID --destination examples/restore
```

By default, restore uses `--overwrite never`. Existing destination files are reported as conflicts. To keep both versions, use:

```bash
backuppilot restore --repo examples/repo SNAPSHOT_ID --destination examples/restore --overwrite rename
```

## Common Commands

```bash
backuppilot backup --repo ./repo
backuppilot backup --repo ./repo --dry-run
backuppilot snapshots --repo ./repo
backuppilot show --repo ./repo SNAPSHOT_ID --files
backuppilot restore --repo ./repo SNAPSHOT_ID --destination ./restore
backuppilot diff --repo ./repo SNAPSHOT_A SNAPSHOT_B
backuppilot diff --repo ./repo SNAPSHOT_A --current ./data
backuppilot verify --repo ./repo
backuppilot verify --repo ./repo --metadata-only --json
backuppilot stats --repo ./repo
backuppilot unlock --repo ./repo
```

## Retention And Garbage Collection

Retention uses a union rule. A snapshot is kept if any selected rule keeps it:

- last `N` snapshots
- snapshots newer than `N` days
- named snapshots
- newest daily snapshots
- newest weekly snapshots
- newest monthly snapshots

Preview a prune operation:

```bash
backuppilot prune --repo ./repo --keep-last 10 --daily 7 --weekly 8 --monthly 12 --dry-run
```

Apply it:

```bash
backuppilot prune --repo ./repo --keep-last 10 --daily 7 --weekly 8 --monthly 12 --yes
```

Pruning removes snapshot metadata and manifests. Object files are reclaimed separately:

```bash
backuppilot gc --repo ./repo --dry-run
backuppilot gc --repo ./repo --yes
```

## Verification

`verify` checks SQLite integrity, foreign keys, snapshot manifests, referenced objects, object hashes in full mode, orphan objects, and leftover temporary files.

```bash
backuppilot verify --repo ./repo
```

Verification reports problems only. It does not delete damaged or orphaned data automatically.

## Restore Drill

`drill` restores the latest snapshot to a temporary directory and compares every file with the snapshot:

```bash
backuppilot drill --repo ./repo --max-age-hours 26
```

It exits with code 6 when a file differs or the snapshot is too old.

## Scheduled Backups With Ansible

The role in [ansible](ansible) installs BackupPilot on Ubuntu 24.04 or Debian 13 and schedules backups and
restore drills with systemd timers:

```bash
cd ansible
cp inventory.example.ini inventory.ini   # list your servers
ansible-playbook playbook.yml --check --diff
ansible-playbook playbook.yml
```

All settings are in [defaults/main.yml](ansible/roles/backuppilot/defaults/main.yml). The
[disaster recovery guide](docs/disaster-recovery.md) covers the targets, alerts and recovery steps. CI runs
[the whole recovery](scripts/dr-test.sh) on every push and once a week.

## Configuration

Repository defaults are stored in `config.json`. The main options are:

- `source`
- `includes`
- `excludes`
- `compression`
- `max_file_size`
- `hash_buffer_size`
- `preserve_permissions`
- `preserve_times`
- `allow_symlinks_on_restore`
- `lock_stale_seconds`
- `retention`

Command line options override config values for a single run.

## Exit Codes

| Code | Meaning |
| ---: | --- |
| 0 | success |
| 1 | unexpected error |
| 2 | invalid arguments |
| 3 | repository error |
| 4 | source error |
| 5 | lock error |
| 6 | integrity error |
| 7 | restore conflict |
| 130 | interrupted |

## Notes

BackupPilot is local-first. It does not provide encryption, remote storage, or background sync. Symlinks are recorded during backup, but restore only recreates them when explicitly enabled.
