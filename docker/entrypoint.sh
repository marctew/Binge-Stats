#!/bin/sh
# Runs as root only long enough to give /data to PUID:PGID, then drops privileges.
set -e
mkdir -p /data
if [ "$(id -u)" = "0" ]; then
  chown -R "${PUID}:${PGID}" /data
  RUN="setpriv --reuid=${PUID} --regid=${PGID} --clear-groups"
else
  RUN=""
fi
case "$1" in
  web)   # 12 threads: up to 4 event streams each, leaving 8 for everything else. The access log has the path without the query string and no referrer, so ?token= never lands in it
    # --keep-alive: longer than the 90 s cloudflared keeps idle connections. On gunicorn's default 2 s, it closed them as
    # cloudflared was reusing them, and those requests came back as 502s: a page with no CSS (Box Office, 30 Dec 2026).
    exec $RUN gunicorn -k gthread -w 2 --threads 12 -b 0.0.0.0:8181 --keep-alive 120 \
      --access-logfile - --access-logformat '%(h)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s "%(a)s"' \
      --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      'bingestats:create_app()' ;;
  worker)
    exec $RUN python -m bingestats worker ;;
  *)
    exec $RUN python -m bingestats "$@" ;;
esac
