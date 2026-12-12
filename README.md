# Netdecker

[![ci](https://github.com/shuft/netdecker/actions/workflows/ci.yml/badge.svg)](https://github.com/shuft/netdecker/actions/workflows/ci.yml)
[![Docker Hub](https://img.shields.io/docker/v/shufter/netdecker?label=docker%20hub&sort=semver)](https://hub.docker.com/r/shufter/netdecker)
[![MIT licence](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

**Which Netrunner decks can you build from the cards you own?** Netdecker checks every decklist published on
NetrunnerDB against your collection, and shows you the ones you can sleeve up tonight, and the cards that would
unlock the most of the rest.

Photograph your binder pages and an AI recognises the cards for you. Netdecker runs on your own computer or home server,
in one container, and keeps everything in one folder.

![The deck browser: decks you can build from your collection, with the cards each one is missing](docs/screenshots/decks.png)

## What it does

- **Decks you can build.** Every published decklist, filtered by how many cards you're missing (none, up to 1, up to
  2), side, faction, identity, date and popularity. Each deck shows the cards you lack and the cards that are
  already in another constructed deck.
- **Most wanted.** The cards that would complete the most decks, so you know what to trade for next.
- **Your collection from photos.** Drop a zip of binder-page photos. A vision AI processes each photo three times
  (and, if you like, each card again from a close-up), and the Review screen shows what it recognised over each
  photo, so you can fix any mistakes. Your binders are your collection: each pocket counts as many copies as it
  holds.
- **Sets.** The sets in your binders are discovered from the photos, with the cards each one is missing. Sets and
  cards that aren't in a binder can be manually added.
- **Constructed decks.** Construct a deck and its cards keep counting while they're out of your binders, never
  twice. The Pull list says which binder and page to take each card from.
- **Yours to keep.** Your data stays on your machine, with a backup copy after every change and one for each of the
  last 14 days with changes.

![Review: what the AI recognised in each pocket, drawn over the photo](docs/screenshots/review.png)

<table><tr>
<td><img src="docs/screenshots/most-wanted.png" alt="Most wanted: the cards that would complete the most decks"></td>
<td><img src="docs/screenshots/settings.png" alt="Settings: the AI server, NetrunnerDB and storage"></td>
</tr></table>

## Quick start

You need Docker. Save [docker-compose.yml](docker-compose.yml) in a new folder, set `ALLOWED_HOSTS` in it to the
name or address you'll use to open Netdecker from other devices, and start it:

```
docker compose up -d
```

Or, without Compose:

```
docker run -d --name netdecker -p 8080:80 -v "$PWD/data:/data" -e ALLOWED_HOSTS=netdecker.local ghcr.io/shuft/netdecker
```

Open <http://localhost:8080/>. Then, on **Settings**:

1. **NetrunnerDB, Refresh now** downloads the published decklists. The first time takes most of an hour: about
   5,000 requests, one day of decks at a time, gently. After that, a refresh fetches only the last couple of
   months again.
2. **AI configuration**, to process card photos: see below. To manually add your collection instead, skip this step.

Images for Intel and 64-bit ARM machines (such as a Raspberry Pi 4 or 5) are published on GitHub
(`ghcr.io/shuft/netdecker`) and [Docker Hub](https://hub.docker.com/r/shufter/netdecker) (`shufter/netdecker`). `:latest` is the newest release; `:edge` is the newest code.

## Processing card photos

Netdecker sends each photo to an AI server that speaks the OpenAI API and has a **vision model**. It can be on your
own hardware (Ollama, LM Studio, llama.cpp's server, vLLM) or a hosted service. On **Settings, AI configuration**,
set its address (for example `http://host.docker.internal:11434/v1` for Ollama on the same computer; without
Compose, add `--add-host=host.docker.internal:host-gateway` to `docker run` for that), an API key if it needs one,
and pick the model. **Test** tries it on a photo.

Good photos give good results: one binder page per photo, flat, in even light, with the card names readable. A
batch of photos goes in as a zip, on **My collection, Binders**.

The API key is only ever sent to the address it was saved with.

## Updating

`docker compose pull && docker compose up -d`. Your data isn't touched. What changed is on the
[Releases](https://github.com/shuft/netdecker/releases) page.

## Behind a reverse proxy

Netdecker works at the root of a name or under a path, such as `/netdecker/`: its pages ask for everything by
relative addresses. The proxy should strip the path, pass the `Host` header through, and allow big uploads and long
requests (a Test on Settings can take minutes). Add the name people use to `ALLOWED_HOSTS`. With nginx:

```nginx
location = /netdecker { return 301 /netdecker/; }
location /netdecker/ {
    proxy_pass              http://netdecker:80/;
    proxy_set_header        Host $http_host;
    client_max_body_size    0;      # zips of photos
    proxy_request_buffering off;
    proxy_read_timeout      600s;   # Test
}
```

To take connections only from the proxy, set `BIND` to Netdecker's address on the network it shares with the proxy.

## Backups

Everything is in the `data` folder: back it up. Inside, `collection/` holds the database
(`netdecker.db`), a copy made after every change (`netdecker-snapshot.db`, and `netdecker-dump.sql` as plain SQL),
and in `backups/` the collection as it was at the end of each of the last 14 days with changes. Back up the copies:
the live file can be caught mid-write.

To restore: stop Netdecker, copy the snapshot or a day's copy over `netdecker.db`, delete `netdecker.db-wal` and
`netdecker.db-shm`, and start it.

Your photos and what the AI recognised are only in `photos/` and `collection/runs/`. NetrunnerDB's data and the card
pictures can be downloaded again.

## Security

Netdecker is made for a home network. **There is no sign-in**: anyone who can reach it can change your collection
and delete your photos. Don't make it reachable from the internet. What it does protect against:

- It answers only to its own names (`ALLOWED_HOSTS`, besides localhost), so a web page elsewhere can't use your
  browser to reach it.
- It accepts changes only from its own pages, with size limits (1 MB requests; 4 GB and 3,000 files per zip).
- Its pages run nothing inline and load nothing from elsewhere (a strict Content-Security-Policy).
- It serves HTTPS if you give it a certificate (`TLS_CERT` and `TLS_KEY`), or sits behind a proxy that does.
- The container runs it as an ordinary user, not root.
- The AI key is stored in plain text in the database and its backups.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Settings from the environment

| Variable | What it sets | Default |
|---|---|---|
| `ALLOWED_HOSTS` | names Netdecker answers to besides localhost, comma-separated, any port | none |
| `BIND`, `PORT` | where it listens | `127.0.0.1`, `8765`; in the container `0.0.0.0`, `80` |
| `TLS_CERT`, `TLS_KEY` | PEM files: serve HTTPS | HTTP |
| `RUN_AS` | the user to become once the port is open, when started as root | in the container: `netdecker` |
| `NETDECKER_DB`, `_PHOTOS`, `_RUNS`, `_NRDB`, `_IMAGES` | where the data is (`catalogue/paths.py`) | beside the code; in the container, under `/data` |

Everything else is on the Settings page. More on running the container: [docker/README.md](docker/README.md).

## Development

Netdecker is Python's standard library and SQLite on the server, plain HTML, CSS and JavaScript in the browser,
and no build step. Python 3.9 or later runs it; processing photos also needs `pip install -r requirements.txt`
(Pillow, which needs Python 3.11 or later).

```
python3 catalogue/db.py create     # an empty collection: catalogue/netdecker.db
bash catalogue/refresh.sh          # the cards, sets, set symbols and decklists from NetrunnerDB (needs curl)
python3 catalogue/serve.py         # http://127.0.0.1:8765/
```

`./check.sh` runs the tests on throwaway copies (your data isn't touched), and pyflakes and node's syntax check if
you have them. GitHub Actions runs it on every push, builds the image and tries it out.

## Credits

Netdecker is an unofficial fan project. It isn't affiliated with or endorsed by Null Signal Games, Fantasy Flight
Games or NetrunnerDB. Card data, decklists and card images come from [NetrunnerDB](https://netrunnerdb.com)'s public
API; Netrunner and its cards belong to their owners. Thanks to the NetrunnerDB team and everyone who publishes
decklists there.

The set symbols are downloaded from NetrunnerDB at each refresh, not shipped with Netdecker, and remain their owners':
Fantasy Flight Games, and Null Signal Games (under [CC BY-ND 4.0](https://creativecommons.org/licenses/by-nd/4.0/)).

## Licence

[MIT](LICENSE).
