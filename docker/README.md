# Running the container

The [README](../README.md) has the quick start. This is the detail: what's in `/data`, who the container runs as,
and how to look inside.

## The data

The image holds code only. Everything Netdecker keeps is under `/data`, which you mount from the host:

| Folder | What's in it |
|---|---|
| `collection/` | the database (`netdecker.db`), its backups (`netdecker-snapshot.db`, `netdecker-dump.sql`, `backups/`), and what the AI recognised in each batch (`runs/`) |
| `photos/` | your card photos, one folder per batch |
| `nrdb/` | NetrunnerDB's card data, set symbols and decklists: downloaded again by a refresh |
| `card-images/` | card pictures, fetched from NetrunnerDB as they're needed |

On first start on an empty folder, Netdecker fetches NetrunnerDB's card data and set symbols (a few seconds) and
creates an empty collection. Decklists come with **Settings, NetrunnerDB, Refresh now**.

## The user

The container runs Netdecker as `netdecker` (uid and gid 10001), not root. The entrypoint starts as root to prepare
`/data` and hands anything in it that someone else owns to `netdecker`; the server opens port 80, then switches to
`netdecker` before it reads any data (`RUN_AS`). So on the host, the data folder belongs to uid 10001.

Run commands inside as that user too (`docker exec -u netdecker …`): a file root leaves in `/data` can't be changed by
Netdecker until its next start.

If your compose file drops capabilities (`cap_drop`), keep `CHOWN`, `SETUID`, `SETGID` and `NET_BIND_SERVICE`, which
the entrypoint needs. Docker's defaults include them.

## Looking inside

- **Health:** `/api/health` answers `{"ok": true, "version": "…"}` when Netdecker can read its database; Docker's
  health check asks it every minute.
- **The database** (`catalogue/db.py` explains its tables):
  `docker exec -u netdecker netdecker python3 -I /app/catalogue/db.py report`, or `… db.py export /tmp/x` for CSV
  files. Every change is logged: `/api/changes`.
- **A refresh from the command line:** `docker exec -u netdecker netdecker /app/catalogue/refresh.sh`. Netdecker
  notices the new files on the next page load.
- **Logs:** `docker logs netdecker`.

## Networks

Netdecker has to reach two places: NetrunnerDB (for card data, decklists and pictures) and your AI server (for
processing photos). With Docker's default network both work, and an AI server on the same computer is
`http://host.docker.internal:<port>/v1` (the compose file maps that name on Linux). An AI server in a container on a
macvlan or ipvlan network can't be reached from a bridge container on the same host: put Netdecker on that network
too.

## HTTPS

Optional, for a home network. Either set `TLS_CERT` and `TLS_KEY` to PEM files mounted into the container, with
`PORT=443` (and publish that port); or put a reverse proxy in front, and add the name it uses to `ALLOWED_HOSTS`.
