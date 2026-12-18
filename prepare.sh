set -eu
systemctl stop cactus-check 2>/dev/null || true
systemd-run --collect --unit=cactus-check --working-directory=/opt/cactus /usr/bin/python3 observe.py
iptables -C DOCKER-USER -d 169.254.169.254 -j REJECT 2>/dev/null || iptables -I DOCKER-USER -d 169.254.169.254 -j REJECT
if ! docker image inspect python:3.12-slim-bookworm >/dev/null 2>&1; then
 docker pull python:3.12-slim-bookworm || (docker pull mirror.gcr.io/library/python:3.12-slim-bookworm && docker tag mirror.gcr.io/library/python:3.12-slim-bookworm python:3.12-slim-bookworm)
fi
cat >/etc/systemd/system/cactus-monitor.service <<'UNIT'
[Unit]
After=docker.service
[Service]
WorkingDirectory=/opt/cactus
ExecStart=/usr/bin/python3 -u agent.py
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable cactus-monitor
systemctl restart cactus-monitor
if ! test -f .restore-ok; then systemd-run --collect --unit=cactus-restore --working-directory=/opt/cactus /bin/bash restore-check.sh || true; fi
if test -f faults.sh && ! test -e .faults-completed; then
 systemd-run --collect --unit=cactus-faults --working-directory=/opt/cactus /bin/bash faults.sh
fi
