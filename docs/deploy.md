# Running it for real

With nothing set, the server plays the 2024 replay, keeps it in memory, and opens only on the computer it's running on. `.env.example` lists every setting with a line on what it does. Copy it to `.env`, which git ignores, and fill in what you need.

## Before anybody relies on it

- `PORCHLIGHT_LIVE=1` starts it on live weather and grid data. Without it, a restart goes back to January 2024, unless a real Help call was still open.
- `DATABASE_URL` points at Postgres or Tiger Data (TimescaleDB). Every press and answer is stored there, and a restarted server reads them back to pick up the calls that were still open.
- The three `AUTH0_` values let caregivers sign in, and `PORCHLIGHT_COORDINATORS` is the list of who's allowed. Someone who signs in and isn't on it sees their user id, so you can add it.
- `PORCHLIGHT_DEVICE_KEY` is the key the boxes send.
- `PORCHLIGHT_LINK_SECRET` makes each volunteer's link private. The demo links are in this repo, so the server refuses them from other computers.

Run one server process. The open calls live in its memory, so two of them would each know about half.

The people come from `data/demo_people.json`, and there's no page for adding them yet. A real setup means editing that file on the server. Don't commit real names and addresses.

To show the demo to other people, set only `PORCHLIGHT_OPEN=1`. Anyone who can reach the server can then use all of it.

## With Docker

On a machine with Docker, such as a Vultr Ubuntu instance, point the domain's A record at it, put the filled `.env` in the repo's folder, and run

```bash
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```

Caddy serves the app over HTTPS on the domain.

## The Keys page

The service keys can also be typed on the **Keys** page. Paste one, press Test, then Save. They're kept in memory, or in the computer's own password store (Windows Credential Manager or macOS Keychain) if you tick "Remember on this computer". Nothing is written into the project. From another device the page asks for the setup code printed in the server window.

## Live data

Supply and demand come from the AESO's Current Supply Demand API, and the temperature comes from Open-Meteo. There's no feed of emergency declarations, so the server goes by how much generation is still unused. Under 1,000 MW counts as tight and under 500 MW as an alert. We picked those two numbers ourselves.

A caregiver's check-in waits 5 minutes for an answer. `PORCHLIGHT_CHECKIN_TIMEOUT_SECONDS` changes that.

## When something breaks

If the database stops answering, calls carry on from memory and the caregivers' page says so. What's waiting gets written when it's back. If the server goes down too before then, whatever wasn't written is gone.

Without a database, the server only knows what has happened since it started. A box that still has a Help call open notices that the server has forgotten it and sends it again.

If a box doesn't call in for 20 minutes, the first neighbour is asked to check, because its power or Wi-Fi may be out.
