#!/bin/sh
# Pull the latest main, upgrade the modules, restart. Run on tino2 in /root/livestream20.
# Odoo is stopped during the upgrade: a cron running meanwhile (the Meta poll runs every
# minute) makes the upgrade fail with "This cron task is currently being executed".
set -eu
cd "$(dirname "$0")"
git -C social-addons pull --ff-only
docker compose stop odoo
trap 'docker compose up -d' EXIT  # always bring the site back, even if the upgrade fails
docker compose run --rm odoo odoo -c /etc/odoo/odoo.conf -d livestream20 \
  -u livestream_sale,livestream_sepay,livestream_facebook,livestream_instagram,livestream_legal --stop-after-init --no-http
