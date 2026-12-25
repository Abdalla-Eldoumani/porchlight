# The box

The prototype is an Arduino UNO Q, which is two computers on one board. A microcontroller reads the button and the motion sensor and drives the lights, the LED matrix and the vibration motor. A small Linux computer beside it talks to the server over Wi-Fi.

| Part | Pin |
|---|---|
| Motion sensor (Adafruit PIR) | D2 |
| Button, to GND | D3 |
| Vibration motor driver | D5 |
| Green LED, with resistor | D8 |
| Red LED, with resistor | D9 |

There's one button. One press means I'm OK, and two quick presses (within 600 ms) mean Help. Holding it down doesn't repeat. Green stays on for 5 seconds after an I'm OK or movement. Red comes on with a Help press and stays on until the call is closed, even if someone has already said they're going.

The motor is a 3-pin vibration module, with VCC to 5V, GND to GND and IN to D5. If you have a bare motor without a driver, set `PORCHLIGHT_MOTOR_ENABLED` to 0 in the sketch and don't run it from the pin. A check-in buzzes short, short, long. "Someone is coming" buzzes twice.

## When the Wi-Fi is down

A Help press turns the light red straight away, and the box keeps sending it until the server says it has it. It goes out before anything else that's waiting. A small file next to `main.py` remembers it through a power cut. It also remembers a call that's still open, because a blackout can take out the box and the server together, and then the box is the one that tells the server.

Every press is sent with how long ago it happened. An I'm OK from 3:15 that arrives at 4:05 counts for 3:15, so it can't close an alert that opened at 4:00.

## Putting the program on the board

In Arduino App Lab, create a new app. Paste `device/porchlight-box/sketch/sketch.ino` into the sketch and `device/porchlight-box/python/main.py` into the Python part. The two halves go together, so when one changes, update both.

Put a `device_config.json` beside `main.py`. There's an example in the same folder. `server` is the laptop's address on the network, because `localhost` on the board means the board itself. `resident` is the person's id. `key` is the Box key from the Keys page, and without one the server only takes presses from its own computer.

Start the server with `--host 0.0.0.0` so the board can reach it. Put the board and the laptop on the same Wi-Fi, one without client isolation, and on Windows allow Python through the firewall on public networks too. Then press **Run** in App Lab. To start it on power-up, turn on **Run at startup** for the app ([Arduino's instructions](https://docs.arduino.cc/tutorials/uno-q/user-manual/#running-an-app-at-startup)).

## Trying it without a board

`/box.html` on the server is a box you can click, and it uses the same API as the real one.

`tests/test_device.py` compiles the real sketch against fake pins, with the motor on and off, and checks the button timing, the lights and the Python half. It needs a C++ compiler and skips itself without one. It doesn't replace trying it on the board.
