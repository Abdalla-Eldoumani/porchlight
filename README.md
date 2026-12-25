# Porchlight

Porchlight is a check-in box for people who live alone, and a server that asks their neighbours to go and look when something's wrong. It's for older people on their own, people with disabilities, and the nurses, home-care workers, family and neighbours who look in on them.

Each person has a small box by the door. Every morning they press the button once to say I'm OK. If they don't, or if they press it twice for Help, the first person on their list is asked to go and check, then the next, then the coordinator. A caregiver can also ask for a check-in at any time, and if nobody answers it, they decide whether to send someone. When it's very cold and Alberta's grid is under strain, every box asks at once.

![The replay at 4:16 PM. Margaret's box shows a question mark, three homes on a map of Calgary haven't answered, and Sam's phone has a request to check on Margaret.](docs/demo.jpg)

This is the replay at 4:16 PM on January 13, 2024. Ahmed hasn't answered his box, the first neighbour didn't pick up, so it's asking Sam.

**[Watch it run that night in your browser](https://abdalla-eldoumani.github.io/porchlight/docs/).** The real server loads into the tab, about 9 MB, so there's nothing to install. Press Help on Margaret's box and see who gets asked, and when.

## Checking that no call for help gets stuck

The worst thing Porchlight could do is take a call for help and then leave it with nobody. So there's a script that makes up nights and plays them through the real server and the real box program. People press buttons at random. Neighbours say yes and never come. The Wi-Fi drops, the power blinks, the server restarts in the middle of a call, the database goes away, and the clock gets set back. After every minute it checks that each open call is with somebody, or that everybody has been asked and the page says so.

```
$ python -m tests.nights
2,000 made-up nights, 3,563 calls for help, 0 got stuck
```

That takes under a minute once you've done the install below. You should get the same numbers, because night 1 is the same night every time.

## How it works

Every rule is in `server/rules.py`. It covers a Help press, no I'm OK by the person's cutoff time, no movement for 6 hours during the day, a box that has stopped calling in, and the cold-weather check-in, which needs −25 °C or colder and a grid on alert. The rules don't read a clock or touch the network. They're handed the time, so the same code runs live, in the replay and in the made-up nights.

Each person on the list gets 15 minutes before the next one is asked too, or 5 for a Help call. Whoever was asked first can still say yes. If someone says they're going and there's no word 15 minutes after the time they gave, the next person is asked. Once everybody has been asked and nobody's going, the caregivers' page turns red and stays red until somebody does.

If the server dies in the middle of a Help call, it picks the call up again when it comes back. That takes a database, and [docs/deploy.md](docs/deploy.md) has the settings.

The box is an Arduino UNO Q with a button, a motion sensor, two lights, an LED matrix and a vibration motor. It keeps sending a Help press until the server has it. [docs/box.md](docs/box.md) has the wiring and how to load the program. You don't need one to try this, because `/box.html` is a box you can click.

Gemini can word the messages in the neighbour's own language. It gets the facts and writes a sentence or two, and it never decides who's asked. Without a key, a template writes them in English.

## What it doesn't do yet

There's no text message or phone call yet. A volunteer gets a private link, and the request shows up on that page, so it only works if the page is open. A real one would need to text them, and that takes an account with a messaging service and everyone's phone number.

It doesn't diagnose anything, doesn't detect falls, and doesn't replace 911. Motion only shows that someone was moving. It never counts as an I'm OK.

## Run it

Python 3.12 or newer. In Git Bash:

```bash
python -m venv .venv && source .venv/Scripts/activate   # macOS/Linux: .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn server.app:app --port 8000 --loop asyncio:SelectorEventLoop
```

Open http://localhost:8000. It plays January 13, 2024 from 3:15 PM, 30 times faster than it happened, and **Skip ahead** goes to the next thing. When anyone presses Help it drops to real time, so the call plays out as it would.

It only opens on the computer that's running it. To show it to people on the same network, open it up:

```bash
PORCHLIGHT_OPEN=1 python -m uvicorn server.app:app --host 0.0.0.0 --port 8000 --loop asyncio:SelectorEventLoop
```

The tests are `python -m pytest -q`. [docs/deploy.md](docs/deploy.md) covers running it for real, with live data, sign-in, private links, a database and Docker.

## The night it replays

On January 13, 2024 it was between −27 and −34 °C in Calgary. At 3:30 PM the AESO, which runs Alberta's grid, declared an Energy Emergency Alert, and at 6:44 PM every phone in the province got a message asking people to use less electricity. If the power had gone out, the people in the most trouble would have been the ones home alone.

The replay runs on the published record. Hourly prices and demand come from the AESO's pool price report (ets.aeso.ca). Temperatures are Environment Canada's for Calgary International Airport, station 50430. The times of the alerts come from section 1 of the Market Surveillance Administrator's [January and April 2024 Event Report](https://www.albertamsa.ca/assets/Documents/January-and-April-2024-Event-Report.pdf). Those files are in `data/` and keep the terms of the people who published them. The map is OpenStreetMap (© OpenStreetMap contributors).

The residents and volunteers in `data/demo_people.json` are made up. Margaret's box is the real one when it's connected, or the one on the screen. The others are simulated and marked that way.

## Privacy

The box sends I'm OK, Help, and "someone moved". It has no camera and no microphone, and the caregivers' page shows exactly what Margaret's box sent. A volunteer sees a person's address only after saying they're going, and that goes in a log. So does every time a caregiver opens their page or looks at what a box sent.

## Team

Built at Hack the Change 2026 in Calgary by Abdalla Eldoumani, Ibrahim Ahmed, Seyar Hazrat and Abdurahmann Ben Issa.
