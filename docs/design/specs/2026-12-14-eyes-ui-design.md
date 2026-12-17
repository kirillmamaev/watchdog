# Watchdog eyes: animated ASCII face on the Pi's screen

Date: 2026-12-14
Status: approved by the owner on 2026-12-14

## Intent

The Pi has a small HDMI screen showing a text console that logs in automatically. The owner wants that screen to show a pair of animated ASCII eyes from boot. The eyes are mainly a fun face for the device. They're also a visible sign that the watchdog is alive and working: they react to every bot command, squint at strangers, fall asleep when nothing happens, and show when the bot is down.

Later, the eyes may follow people who walk into the room (camera-based). This version must make that easy to add, but doesn't build it.

The owner also wants a Telegram alert whenever a stranger tries to use the bot.

## Goals

- At boot, the console shows full-screen animated eyes without anyone touching the Pi.
- Awake: the pupils glance around a little and the eyes blink from time to time.
- After 10 minutes without any bot command, the eyes fall asleep. Any event wakes them.
- Each event has its own animation: `/photo`, `/start` and `/help`, unknown command, stranger.
- When the bot isn't running or can't reach Telegram, the eyes show it.
- Pressing Esc twice exits to a normal `bash` prompt for troubleshooting. `exit` (or Ctrl+D) at that prompt brings the eyes back.
- The owner gets a Telegram alert when a stranger messages the bot.
- Everything on screen is plain ASCII characters, drawn in colour: light blue by default, red when something is wrong.

## Non-goals (this version)

- Following people with the camera. Only reserve room for it in the design.
- Sound, or any graphics beyond ASCII characters.
- Controlling the IR LEDs.
- Showing anything other than the eyes (no clock, no status text) beyond what the animations below describe.

## Anti-goals

- The eyes breaking the bot. An eyes crash, hang or missing screen must never stop photos or alerts.
- Happy idle eyes while the bot is actually down.
- A stranger flooding the owner's phone with alerts.
- Locking the owner out of the console. Esc twice must always work.
- Personal names in code or docs.

## Constraints

- Raspberry Pi 3 Model B, 1 GB RAM. The bot already runs as a systemd user service (`mamaev-watchdog`).
- Console: `tty1`, auto-login as the Pi user via `agetty --autologin`, runs `bash`. Text mode only, no desktop. Size 80 columns x 22 rows with the Terminus Bold 16x32 font, screen rotated 180° in `cmdline.txt` (handled by the kernel, invisible to programs).
- `TERM=linux` on the console. Python 3.13 with the standard library `curses` module is available.
- The eyes and the bot run as the same user, so they share `$XDG_RUNTIME_DIR` (`/run/user/<uid>`, kept alive by linger).
- `sudo` needs the owner's password. Anything the deploy script does must run without `sudo`.

## Approaches considered

| Approach | Trade-offs | Decision |
| --- | --- | --- |
| **A. Separate eyes program on the console; the bot sends it events over a local socket** | Two programs to deploy. In return, the eyes can't break the bot, the eyes can show "bot down" (they keep running when the bot dies), Esc twice to `bash` is natural (the eyes run in the login shell), and a future person-tracker can send "look here" messages the same way. | **Chosen** by the owner. |
| B. The bot draws to the screen itself | No channel needed, but an animation bug can crash the bot, animation and capture compete in one process, the background service doesn't own the keyboard (Esc to `bash` is awkward), and it can't show "bot down". | Rejected. |
| C. The eyes read the bot's logs | Barely touches the bot, but breaks silently when a log message changes, reacts late, and can't tell "no internet" from "nothing happening". | Rejected. |

## Decided behaviour

### Look

Agreed with the owner from a working prototype (`2026-12-14`):

- Two eyes, 37 columns wide each, 3 columns apart (77 columns in total), centred on the 80x22 screen.
- Each eye has a hand-drawn lid outline with lashes, mirrored so both sides match exactly. The inside of the eye shows a procedurally drawn iris: an `O` ring, radial fibres (`- \ | /` by angle), an `@` pupil with a two-cell glint.
- Lid shapes: **open** (12 rows), **half** (8 rows), **squint** (4 rows), **closed** (2 rows, lashes pointing down), **wide** (14 rows). Each shape is stored as its left half with `~` marking the eye interior. The right half is mirrored (`/`↔`\`, `<`↔`>`, `(`↔`)`).
- The pupils can be placed anywhere inside the eye from a gaze value (`gx`, `gy` in -1..1). Iris and pupil size are parameters (smaller pupils for the wide stare).
- Still to draw, in the same style: **happy** (`^ ^`-shaped lids, for `/help`) and **X** (each eye an `X` inside the open outline, for "bot down").

The prototype renderer is in a throwaway prototype. Its shape tables and iris drawing are the starting point for the real code. (Builder's note: one row of the **wide** shape is a column too long and must be trimmed to 37.)

### Colour

Decided by the owner: the eyes are **light blue**, and the `X X` eyes are **red** to highlight that something is wrong. Each animation can use its own colour as needed.

- The Linux console has 16 colours. "Light blue" is bright blue (blue + bold). If it looks too dark or too purple on the real screen, use bright cyan instead (open check 5).
- **Builder's proposal for the other colours:** the stranger squint is **yellow** (a warning, but not an error), the `/photo` flash is **bright white**, and `z z Z` is plain blue (dimmer, sleepy). Everything else uses the default light blue.
- Colours are set per animation in one table, so changing them is a one-line edit.
- **The normal colour is a setting** (decided by the owner): `WATCHDOG_EYES_COLOUR`, see "Settings for the eyes". It replaces light blue everywhere the default colour is used, including `z z Z` (drawn in the non-bold version of the chosen colour). Red `X X`, the yellow squint and the white flash stay fixed, so warnings always look like warnings.
- If the terminal has no colour support, everything is drawn in the default colour.

### States and animations

| Event or state | Animation |
| --- | --- |
| Awake, idle | Pupils move smoothly to a random spot every 2-6 s, staying mostly near the centre. A blink (open, half, closed, half, open, about 0.3 s) every 3-8 s, sometimes a double blink. |
| 10 minutes without a bot command | Lids slowly lower (open, half, closed over about 2 s), then `z`, `z`, `Z` float up from above the right eye, in a loop, while asleep. |
| Any event while asleep | Lids open slowly, one double blink, then that event's animation. |
| `/photo` received | Wide stare with tiny pupils, centred (about 0.7 s), then a flash (the whole screen filled with `*` for about 0.15 s), then eyes squeezed shut (about 0.4 s), then a blink back to idle. |
| `/start` or `/help` | Eyes look up and to one side as if thinking (about 1 s), then happy `^ ^` eyes (about 1.5 s), then idle. |
| Unknown command from the owner | Confused: pupils roll in a circle twice and a `?` appears above the eyes (about 2 s), then idle. |
| Stranger messages the bot | Squint, pupils sliding left and right, held for about 5 s, then idle. |
| Bot down or Telegram unreachable | Red `X X` eyes, held until the bot is back. Overrides every other state, including sleep. When the bot is back: a wake-up and idle. |

- Only owner commands and strangers count as activity for the 10-minute sleep timer. Bot heartbeats don't.
- The sleep timer starts when the eyes start, so after boot the eyes are awake for 10 minutes.
- Events that arrive during an animation are queued and played in order. If more than 3 are waiting, the oldest are dropped, so the eyes never fall far behind.

### Messages from the bot to the eyes

- A Unix datagram socket at `$XDG_RUNTIME_DIR/mamaev-watchdog/eyes.sock`. The eyes program creates (binds) it. The bot sends to it.
- Each datagram is one small JSON object with a `type`:
  - `{"type": "event", "name": "photo" | "help" | "unknown" | "stranger"}` when the bot receives the command (for `photo`, before the capture starts, so the animation and the photo happen together).
  - `{"type": "status", "telegram": "ok" | "down"}` every 5 seconds.
- Sending is fire-and-forget and must never block or raise in the bot. If the socket doesn't exist or nobody is listening, the bot ignores the error.
- The eyes treat the bot as down if no `status` arrives for 15 seconds, or if the last one says `"down"`.
- The bot reports `"down"` when polling Telegram has been failing for over 30 seconds, and `"ok"` again after the next successful request.
- Unknown message types are ignored, so new types can be added. A future `{"type": "look", "x": ..., "y": ...}` for person tracking fits here.
- The stranger event carries no user details. The eyes don't need them.

### Stranger alerts to the owner

- When the guard ignores an update from a user who isn't the owner, the bot sends the owner a Telegram message in their private chat, for example: `Someone else tried to use the bot. User ID: 123456789, username: @someone, name: Some One.` Username and name are included only when Telegram provides them. The stranger's message text is never included or logged.
- **Rate limit:** at most one alert per stranger per hour. The next alert after that says how many attempts there were since the last alert, for example `Tried 14 times in the last hour.` Counts are kept in memory and reset when the bot restarts.
- The owner writing from a group chat isn't a stranger and gets no alert. Updates with no user get no alert.
- If sending the alert fails, the bot logs it and carries on.
- The eyes squint for every stranger update, rate-limited or not (subject to the queue limit above).

### Starting, exiting and restarting the eyes

- The deploy script adds a marked block to the Pi user's `~/.profile` (idempotent, replaced on each deploy). On `tty1` only, it runs the eyes in a loop:
  - exit code 0 (Esc twice): leave the loop, so the user is at the `bash` prompt.
  - any other exit (crash, or stopped by a deploy): wait 2 seconds and start the eyes again.
- SSH logins and other terminals are unaffected.
- `exit` or Ctrl+D at the `bash` prompt logs out. `agetty` logs in again and the eyes come back.
- Esc twice means two Esc key presses within 1 second. A single Esc does nothing.
- On each deploy, the script stops the running eyes (for example `pkill -f` on the eyes module), and the loop starts the new version.

### Console auto-login on a fresh Pi

- The owner already turned on console auto-login on the current Pi (`/etc/systemd/system/getty@tty1.service.d/autologin.conf`). The README must let anyone rebuild the watchdog from a blank SD card (decided in the first design), so **Builder's call:** `scripts/setup-pi.sh` gets a new idempotent step that turns on console auto-login with `raspi-config nonint do_boot_behaviour B2`, reporting `[ok]` when the drop-in already exists. The README and its manual-steps section document it.
- Auto-login means anyone with a keyboard at the Pi gets a shell as the Pi user. `sudo` still needs the password. This was the owner's choice, and the README notes it.

### Settings for the eyes

- **Builder's call:** the eyes read two optional settings from the same settings file as the bot, `~/.config/mamaev-watchdog/watchdog.env`, so all settings live in one place:
  - `WATCHDOG_EYES_SLEEP_MINUTES`: minutes without a command before the eyes fall asleep. Default `10`.
  - `WATCHDOG_EYES_COLOUR` (decided by the owner): the normal colour of the eyes. One of `light-blue` (default), `blue`, `light-cyan`, `cyan`, `light-green`, `green`, `white`, `light-magenta`, `magenta` (case-insensitive). `red` and `yellow` aren't offered, because they mean something is wrong or suspicious.
- The eyes parse that file themselves (simple `KEY=VALUE` lines, `#` comments), because they don't run under systemd. They don't need the bot token and ignore every other key.
- A missing file, a missing key or a bad value (not a positive number, or not one of the colour names) means that setting's default is used and a warning is logged. The eyes never fail to start because of settings.
- Both settings are added to `deploy/watchdog.env.example`, with the list of colour names. Changing them takes effect the next time the eyes start (for example Esc twice, then `exit`, or the next deploy).

### Screen

- Uses `curses`. Hides the cursor. Restores the terminal on exit, including after a crash or SIGTERM.
- Centres the eyes on whatever size the terminal is. If it's smaller than 77x16, the eyes program shows a short one-line message instead of drawing (it must not crash).
- About 10 frames per second while animating. Lower when nothing moves. CPU use should stay well under 10% of one core on the Pi 3.

## Left to the builder

- Module layout inside `mamaev_watchdog` and the entry point (for example `python -m mamaev_watchdog.eyes`).
- Exact frame timings within the ranges above, easing for pupil movement, and how the flash, `?`, `z z Z`, happy and X frames are drawn, within the style above.
- How the bot detects Telegram reachability (for example error handlers and the time of the last successful poll).
- How the bot sends heartbeats (for example a job in the bot's event loop).
- Test approach. Frame drawing and the state machine should be testable on the Mac without a terminal, with an injectable clock. The `curses` layer should stay thin.
- README additions: what the eyes do, Esc twice and `exit`, how to change the sleep timeout, troubleshooting.

## Open checks during the build

1. Watch the real animation on the Pi's screen with the owner and adjust timings that feel wrong.
2. Check CPU use on the Pi 3 while animating and while asleep.
3. Check that Esc twice, `exit` and a deploy restart all behave as described.
4. Check that stopping the bot service shows `X X` within about 15 seconds, and starting it again brings the eyes back.
5. Check the colours on the real screen with the owner: light blue (bright blue or bright cyan), red, yellow, white.

## Results of the open checks (2026-12-14)

1. **Animations:** the owner checked `/photo`, `/help` and an unknown command on the real screen. All reactions work as designed, and no timing changes were needed. Sleep after 10 minutes and the stranger squint are covered by unit tests (`test_falls_asleep_after_sleep_minutes`, `test_stranger_squints_in_warning_colour`).
2. **CPU:** the eyes use about 3% of one core while awake on the Pi 3.
3. **Exits:** a deploy restarts the eyes through the `.profile` loop. Esc twice gives a `bash` prompt and `exit` brings the eyes back, checked by the owner on the Pi's keyboard.
4. **Down:** stopping the bot showed red `X X`, and the eyes recovered when it started again. The eyes process kept running throughout.
5. **Colours:** light blue (bright blue on the Linux console) looks right to the owner. No switch to cyan needed.
