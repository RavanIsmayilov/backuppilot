#!/usr/bin/env bash
# Install the role on this machine, lose the data and recover it.
# It writes to /srv, /opt, /etc and /var, so it runs only on a throwaway machine such as a CI runner.
set -euo pipefail
cd "$(dirname "$0")/.."

[ "${CI:-}" = true ] || { echo "this changes the system: run it in CI, or with CI=true on a throwaway VM" >&2; exit 1; }

repo=/var/backups/backuppilot/demo
metrics=/var/lib/prometheus/node-exporter
bp() { sudo /opt/backuppilot/bin/backuppilot "$@"; }
pass() { echo "ok    $1"; }
fail() { echo "FAIL  $1" >&2; sudo journalctl --unit 'backuppilot-*' --no-pager --lines 40 >&2; exit 1; }
job() { sudo systemctl start "backuppilot-$1@demo.service"; }
play() { ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook --inventory localhost, ansible/tests/playbook.yml; }

sudo mkdir -p /srv/dr-demo/config /srv/dr-demo/cache
sudo chown -R "$USER" /srv/dr-demo
for i in $(seq 200); do head -c 20000 /dev/urandom >"/srv/dr-demo/file-$i"; done
echo "secret" >/srv/dr-demo/config/app.env
chmod 600 /srv/dr-demo/config/app.env
echo "skipped" >/srv/dr-demo/cache/page

play
play | tee /tmp/second-run
grep -q 'changed=0 ' /tmp/second-run || fail "a second run of the role changes nothing"
pass "a second run of the role changes nothing"

for timer in backup drill; do
  systemctl is-active --quiet "backuppilot-$timer@demo.timer" || fail "the $timer timer is active"
done
pass "both timers are active"

job backup || fail "scheduled backup"
job drill || fail "restore drill"
sudo grep -h timestamp "$metrics"/backuppilot_{backup,drill}_demo.prom || fail "metrics"
pass "backup and restore drill succeed and write metrics"

sudo mv /srv/dr-demo /srv/dr-demo.lost
snapshot=$(bp snapshots --repo "$repo" --json | python3 -c 'import json, sys; print(json.load(sys.stdin)[-1]["id"])')
bp restore --repo "$repo" "$snapshot" --destination /srv/dr-demo
sudo diff --recursive --exclude cache /srv/dr-demo.lost /srv/dr-demo || fail "restored files are identical"
[ "$(sudo stat -c %a /srv/dr-demo/config/app.env)" = 600 ] || fail "file mode"
[ ! -e /srv/dr-demo/cache ] || fail "excluded files stay out of the backup"
pass "lost data is recovered with content and permissions"

echo '{"pid": 999999999, "created_at": "2020-01-01T00:00:00Z"}' | sudo tee "$repo/repo.lock" >/dev/null
job backup || fail "backup after a crash"
pass "a lock left by a crash does not stop the next backup"

object=$(sudo find "$repo/objects" -type f -print -quit)
echo damaged | sudo tee "$object" >/dev/null
if job drill 2>/dev/null; then fail "the drill missed a damaged backup"; fi
pass "the drill service fails on a damaged backup"
