# Disaster recovery

A backup counts only when a restore from it works. This guide sets the targets, says how they are tested, and
lists the steps for a real recovery.

## Targets

| Target | Meaning | Default | Set by |
| --- | --- | --- | --- |
| RPO | How much work may be lost | 26 hours | `backuppilot_schedule`, `backuppilot_max_age_hours` |
| RTO | How long a recovery may take | Measure it | `restore_seconds` in the drill report, plus the time for a new server |

The drill service fails when the latest snapshot is older than the RPO.

## What runs on its own

| When | Service | What it does |
| --- | --- | --- |
| Daily, 02:00 | `backuppilot-backup@NAME` | Backup, retention, cleanup, metadata check |
| Sunday, 04:00 | `backuppilot-drill@NAME` | Reads every object, restores the latest snapshot to a temporary directory and compares each file |

Both write the time of their last success for the Prometheus node exporter. Alert on its age, which also catches
a timer that never ran:

```yaml
- alert: BackupTooOld
  expr: time() - backuppilot_last_success_timestamp_seconds{action="backup"} > 26 * 3600
- alert: RestoreDrillTooOld
  expr: time() - backuppilot_last_success_timestamp_seconds{action="drill"} > 8 * 86400
```

## Keep a copy elsewhere

The role stores backups on the server itself. That covers a deleted file, but not a lost server. Copy the
repository to another machine that pulls it, so that an attacker on the server cannot delete the copy:

```bash
rsync --archive --delete root@web-1:/var/backups/backuppilot/ /backups/web-1/
```

Run it when no backup is running, and check the copy with `backuppilot verify --repo /backups/web-1/NAME`.
Backups are not encrypted, so protect the copy like the original data.

## Recover a file or directory

```bash
sudo -i
export PATH=/opt/backuppilot/bin:$PATH repo=/var/backups/backuppilot/NAME
backuppilot snapshots --repo $repo
backuppilot restore --repo $repo SNAPSHOT --path config/app.env --destination /tmp/recovered
```

Compare the result with the live file before you replace it. `restore` never overwrites files by default.

## Recover a lost server

1. **Announce it.** Say what is down, and note the time. The RTO clock started with the outage.
2. **Create the server** and stop the service that uses the data.
3. **Install the role** with `ansible-playbook playbook.yml --limit NAME`.
4. **Stop the timers**, so that no backup of an empty directory starts:
   `systemctl stop 'backuppilot-*@NAME.timer'`
5. **Copy the repository back** from the other machine to `/var/backups/backuppilot/NAME`.
6. **Check it:** `backuppilot verify --repo $repo`
7. **Restore** to the original path: `backuppilot restore --repo $repo SNAPSHOT --destination /srv/website`
8. **Set the owner.** Snapshots store permissions but not owners: `chown -R www-data: /srv/website`
9. **Start the service**, test it, then start the timers again.
10. **Write down** the time each step took and what was missing in this guide.

## When a job fails

```bash
systemctl list-timers 'backuppilot-*'
systemctl --failed
journalctl -u backuppilot-backup@NAME --since yesterday
```

| Message | Cause and fix |
| --- | --- |
| `repository is locked` | Another job is running. The service tries again after 5 minutes. |
| `file changed while storing` | The file was written during the backup. Exclude logs. For a database, back up a dump, not its live files. |
| `object_missing`, `object_hash`, `object_read` | The backup is damaged. Check the disk (`dmesg`, `smartctl -a`), and restore the repository from the other copy. The next backup replaces missing objects whose files still exist. |
| `latest snapshot is older than` | Backups stopped. Look at the log of the backup service. |
