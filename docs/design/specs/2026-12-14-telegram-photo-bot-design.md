# Watchdog POC: Telegram photo on request

Date: 2026-12-14
Status: approved by the owner on 2026-12-14

## Intent

The owner wants to check on a place while they're away. A Raspberry Pi with a camera watches it. They send `/photo` to their own Telegram bot, and the Pi replies with a fresh photo, day or night.

This is the first, deliberately small feature. The code is the base for later features such as motion detection and image recognition, so it should be easy to extend.

## Goals

- `/photo` returns a fresh photo in about 5 seconds in daylight and about 10 seconds at night. At night, the owner prefers a clearer photo over a faster one.
- Photos are usable in daylight and in a completely dark room.
- Only the owner's Telegram account can use the bot.
- The bot survives reboots and crashes without manual steps.
- All work is committed to this repo and can be deployed again from scratch.

## Non-goals (this version)

- Motion detection, alerts, person or object recognition.
- Video, time-lapse or photo history.
- Using the Pi's small HDMI screen.
- Multiple users or groups.

## Anti-goals

- Anyone other than the owner getting a photo or any reply.
- Exposing the Pi to the internet (no open ports, no port forwarding, no webhooks).
- Secrets (bot token, user ID) in git.
- Photos kept on the Pi after sending.

## Constraints

- **Hardware:** Raspberry Pi 3 Model B, 4 cores, 904 MB RAM (about 750 MB free at idle).
- **Camera:** OV5647 (Camera Module v1), NoIR version (no infrared filter, pink tint in daylight). Mounted upright, no rotation needed. Two IR LED boards attached, probably switching on by themselves in the dark via built-in light sensors (to be confirmed, see Open checks).
- **OS:** Raspberry Pi OS Lite 64-bit, Debian 13 Trixie, Python 3.13.5. No desktop.
- **Access:** SSH alias `watchdog.lan`, your Pi user, key-only. `sudo` needs the owner's password, so any `sudo` step is run by the owner by hand and must be listed as a one-time setup step.
- **Camera tuning file:** `/usr/share/libcamera/ipa/rpi/vc4/ov5647_noir.json` exists on the Pi.
- `python3-picamera2` is **not installed** yet. It must come from apt, not pip.

## Approaches considered

| Approach | Trade-offs | Decision |
| --- | --- | --- |
| **A. Python bot (`python-telegram-bot`) + `picamera2`** | One program, full control over exposure and the day/night switch. Grows into motion detection and recognition, which also need Python and in-process frames. Needs a one-time apt + pip install. | **Chosen** by the owner, for future extension and motion detection. |
| B. Python bot calling `rpicam-still` | Least code, but a new process per photo (slow on a Pi 3), day/night needs two shots, and would be rewritten as A for motion detection. | Rejected. |
| C. Shell script with `curl` + `rpicam-still` | Almost no dependencies, but fragile JSON handling and no path to image recognition. | Rejected. |

## Decided behaviour

### Commands

- `/photo`: take a photo and send it.
- `/start` and `/help`: reply with a short list of commands.
- Any other message from the owner: short "unknown command" reply plus the list.
- Commands are registered with Telegram (`setMyCommands`) at startup, so they show in the bot menu.

### Access control

- The bot handles updates only from one Telegram user ID, set in config.
- Updates from any other user get **no reply** and are logged at info level (user ID only, no message text).

### Connection to Telegram

- Long polling. The Pi makes outgoing connections only.
- Long polling timeout: 30 seconds (agreed with the owner). Commands arrive instantly. When idle, the Pi makes about 2 requests a minute.

### Photo capture

- The camera is started on each `/photo` request and stopped afterwards. It isn't kept running between requests.
- The camera always uses the NoIR tuning file, because the sensor has no IR filter in any lighting.
- After start, the camera runs for about 1 second so auto exposure and white balance settle. The bot then reads the light level (`Lux` from the frame metadata).
- **Day mode** (light level at or above a threshold): normal colour photo.
- **Night mode** (below the threshold): exposure allowed to run longer (frame duration limit raised), photo converted to black and white.
- The threshold is a config value. Its default is found by testing in the real room (see Open checks).
- **Builder's call:** the IR LEDs may make a dark room read as bright, so `Lux` alone may not separate day from night. If testing shows that, the builder may also use other frame metadata (exposure time, analogue gain) or how much colour the frame has. This only changes how the mode is picked, not the behaviour.
- **Night timing (decided by the owner):** quality over speed. Allow long exposures, up to the ~10 second budget for the whole request. The camera stays off between requests. Keeping it always on is deferred to the motion detection feature.
- Requests are handled one at a time. A second `/photo` that arrives during a capture waits for the first one to finish.

### Sending

- Sent as a normal Telegram photo (Telegram shrinks it to about 1280 px), with a short caption: time taken and mode (day/night).
- The image is kept in memory or a temp file and deleted right after sending. Nothing is stored on the Pi.
- While capturing, the bot shows Telegram's "sending photo" status.

### Errors

- If the camera fails, the owner gets a short error reply ("Camera error, see logs") and the full error goes to the log.
- Network errors to Telegram are retried by the library. The service keeps running.

### Running on the Pi

- Runs as a **systemd user service** for your Pi user, with lingering turned on, so it starts at boot without a login. Restarts on failure. Logs go to the journal (`journalctl --user-unit mamaev-watchdog`).
- Using a user service (not a system one) means deploys and restarts need no `sudo`.

### Config and secrets

- Config file on the Pi only, outside the repo, readable only by your Pi user: bot token, allowed user ID, light threshold, log level.
- The repo has an example file with placeholders. The real file is in `.gitignore`.

### Deploy

- The code lives in this repo on the Mac. A deploy script copies it to the Pi over SSH (`watchdog.lan`), installs Python dependencies into the Pi's virtual environment, and restarts the service. The Pi doesn't need GitHub access.
- The virtual environment is created with `--system-site-packages`, so it can use the apt-installed `picamera2`.

### One-time setup on the Pi (the owner runs these, they need `sudo`)

- Install `python3-picamera2` (without recommended GUI packages).
- Turn on lingering for your Pi user.

### One-time setup in Telegram (the owner does this)

- Create the bot with BotFather and get the token.
- Find their own Telegram user ID.

## Left to the builder

- Repo layout and module names. **Package name (decided by the owner):** `mamaev-watchdog`, imported as `mamaev_watchdog`. Not `watchdog`, which clashes with a popular PyPI package.
- Exact capture resolution and night frame duration limit. The 2x2 binned full-view mode (1296x972) is a sensible start, because it covers the whole sensor and gathers more light than smaller crops.
- Config file format and exact path.
- Test approach. Core logic (access check, day/night choice, command routing) should be testable on the Mac without a camera, with the camera behind a small interface.
- Dev tooling on the Mac (formatter, linter, dependency pinning).
- README wording. **Decided by the owner:** the README must let anyone reinstall the watchdog on a brand new Pi from this repo, from a blank SD card to a working bot. A `scripts/setup-pi.sh` script, run once with `sudo`, does the system setup (packages, key-only SSH, linger, display rotation and font).

## Open checks during the build

1. **IR LEDs:** take a photo in the fully dark room and confirm the LEDs switch on by themselves. If they don't, raise it with the owner before going further, because GPIO control would add wiring and code.
2. **Light threshold:** measure the light level in the room with lights on, lights off and in daylight, then set the default threshold.
3. **Capture time:** confirm `/photo` replies in about 5 seconds by day and about 10 seconds at night on the Pi 3. If night goes well over 10 seconds, shorten the night exposure limit first. Keeping the camera always on needs the owner's agreement.

## Results of the open checks (2026-12-14)

1. **IR LEDs:** each board's light sensor only reacts to direct bright light, so normal room light never switches the LEDs off. The owner set both boards to stay on all the time. Software control of the LEDs (GPIO with a transistor, or a small LED shining on each sensor) is a candidate for a later feature.
2. **Light threshold:** with the IR LEDs always on, the dark room reads about 60 lux and the lamp-lit room about 251 lux (exposure 43-67 ms, gain 4-8). The default threshold is set to **120 lux**. Colour saturation (12 vs 21 on a 0-255 scale) separated the scenes less clearly, so it isn't used.
3. **Capture time:** day photos take 2.0-2.6 s. A dark-room photo with normal exposure was clear enough for the owner, so night mode **only switches to black and white** by default (`PiCamera(night_long_exposure=False)`), which keeps night photos at about 2 s. The long exposure remains available behind that switch.
