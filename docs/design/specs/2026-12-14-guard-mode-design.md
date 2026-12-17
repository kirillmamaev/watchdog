# Watchdog guard mode: motion alerts, ignore grid, back-online messages

Date: 2026-12-14
Status: approved by the owner on 2026-12-14

## Intent

The owner wants the watchdog to actively watch a place while they're away. In guard mode the camera stays on and watches for motion. When something moves, the owner gets a burst of photos on Telegram. The owner turns guard mode on with `/guard` and off with `/rest`. The eyes on the screen look stern while guarding.

Because a guarding watchdog that silently goes offline is worse than none, the watchdog also tells the owner every time it comes back online, and guard mode survives restarts.

## Goals

- `/guard` starts watching for motion. `/rest` stops it and turns the camera off.
- Motion while guarding sends a burst of 3 photos, 1 second apart, as one Telegram album. Then quiet until there's been no motion for about 1 minute. Repeat while guarding.
- Parts of the picture can be ignored, by numbered grid cells. The settings file holds the list. `/ignore` edits it from Telegram. `/grid` shows the numbered grid on a photo.
- Guard mode is remembered across restarts and power cuts.
- The bot messages the owner every time it comes back online, with how long it was offline and whether guard mode is on.
- `/photo` keeps working while guarding.
- The eyes show a stern "guarding" look, scan the room, and look towards detected motion.

## Non-goals (this version)

- Recognising people, faces or objects. Any large enough change counts as motion.
- Recording video or keeping photos on the Pi.
- Controlling the IR LEDs (they're always on, see the photo bot design).
- Alerts when the watchdog goes offline. The Pi can't send them while offline. An outside "dead man's switch" service is a possible later feature.
- Changing the check interval or sensitivity from Telegram (settings file only).

## Anti-goals

- Coming back from a restart silently disarmed while the owner thinks the room is guarded.
- Flooding the owner with photos.
- Damaging the settings file (it holds the bot token) when `/ignore` edits it.
- `/photo`, the burst and motion detection fighting over the camera.
- False alarms from light changes (lamp switched on, sun through a window).
- Personal names in code or docs.

## Constraints

- Raspberry Pi 3 Model B, 1 GB RAM, OV5647 NoIR camera with IR LEDs always on, `picamera2` from apt. Only one program can use the camera at a time.
- The camera's power rail (`cam1-reg`) is on only while the camera is open (measured). Today the bot opens it per `/photo` for about 2 seconds.
- Existing pieces this builds on: `PiCamera` (day/night choice by `Lux`, threshold 120, NoIR tuning, black and white at night), the bot's owner-only access check (the function is currently named `guard` in `bot.py`. **Decided by the owner:** rename it to `access_guard` as the first build step, in its own commit, with no behaviour change; old design docs stay as written), the bot-to-eyes socket protocol, `TelegramHealth` and the heartbeat, the settings file `~/.config/mamaev-watchdog/watchdog.env` (mode 600, loaded by systemd `EnvironmentFile=`), and the existing rule that a bad setting at start-up stops the service with exit code 2.
- `sudo` needs the owner's password. Nothing here may need `sudo`.

## Approaches considered

| Approach | Trade-offs | Decision |
| --- | --- | --- |
| **A. The bot owns the camera while guarding** | More complex bot (a camera manager with "off" and "guarding" states). In return, one owner of the camera: `/photo`, the burst and detection share it cleanly, and everything is one deploy. | **Chosen** by the owner. |
| B. A separate guard service owns the camera | Isolation, but `/photo` while guarding must ask the guard service for the picture; more messaging, two programs using the token. | Rejected. |
| C. An existing motion tool (`motion`, the camera tools' motion stage) | Less code at first, but no numbered ignore grid, weak light-change handling, no eye reaction, heavy on a Pi 3, same camera clash. | Rejected. |

## Decided behaviour

### Commands

| Command | Reply and effect |
| --- | --- |
| `/guard` | `Guarding. Watching for motion in 10 seconds.` Starts guard mode (saved). Already guarding: `Already guarding.` |
| `/rest` | `Resting. Camera off.` Stops guard mode (saved), camera off. Not guarding: `Already resting.` |
| `/photo` | As today. While guarding, taken from the running camera. |
| `/grid` | A fresh photo with the numbered 4x3 grid drawn on it, ignored cells marked. Caption lists the ignored cells, for example `Ignored cells: 9, 10, 17-20` or `Ignored cells: none`. |
| `/ignore` | Shows the current ignored cells. |
| `/ignore 4,8,10-12` | Replaces the list, saves it to the settings file, applies immediately (also mid-guard). Reply: `Ignoring cells: 9, 10, 17-20.` Bad input: a short error that says what's wrong, nothing changes. |
| `/ignore none` | Clears the list. Reply: `Ignoring no cells.` |
| `/start`, `/help` | List all commands. The Telegram command menu includes the new ones. |

Command replies use the same owner-only rules as today. Each command sends its eye event (below).

### Guard mode and motion detection

- **Start delay:** 10 seconds after `/guard` (and after a restart into guard mode) before detection starts, so the owner can leave the room.
- **Checks:** every `WATCHDOG_GUARD_CHECK_SECONDS` (default `0.5`, so 2 checks per second, decided by the owner). Each check compares a small black-and-white frame from the running camera with a reference frame. One check above the threshold triggers the burst (no second confirming check).
- **What counts as motion:** the share of changed pixels, counted only in cells that aren't ignored, is at or above the sensitivity threshold. `WATCHDOG_GUARD_SENSITIVITY`: `low`, `medium` (default) or `high`. Starting thresholds (Builder's proposal, tuned in the room test): about 3%, 1% and 0.5% of the watched area.
- **Light changes:** if most of the picture changes at once, or the overall brightness jumps, it's a light change, not motion. The detector takes a new reference frame and waits a few seconds before checking again.
- **Burst:** on motion, 3 full-size photos 1 second apart from the same running camera, with the usual day/night choice. Sent as one Telegram album (media group) with the caption `Motion detected, 14 Dec 2026 21:03:05` on the first photo. Photos are kept in memory only.
- **Quiet period:** after a burst, no new burst until there's been no motion for 60 seconds. Then the next motion starts a new burst.
- **Constant motion** (for example a curtain moving non-stop) means one burst and then quiet for as long as it continues. That's logged. Ignoring the cells that cover the curtain is the fix.
- **Camera failure while guarding:** the owner gets `Guard camera error. Retrying every 30 seconds.` once. The bot retries every 30 seconds and sends `Guard camera working again.` when it recovers. Guard mode stays on.
- **Camera freeze** (a capture or check that doesn't return, during guarding or a `/photo`; agreed with the owner): a frozen camera can only be cleared by restarting the bot, as `/photo` already does (`os._exit(1)`, systemd restarts it). Before exiting, the bot records the reason and time in the state file. The next back-online message says `Restarted after the camera froze.` After **3 freezes within 15 minutes**, the bot stops guarding (saved as resting) and tells the owner `The camera keeps freezing, so guard mode is paused. Send /guard to try again.` instead of restarting into guard mode again.
- **`/rest`** stops detection and closes the camera, so its power rail turns off.

### The ignore grid

- The picture is split into 4 columns x 3 rows = 12 cells (the camera's 4:3 shape gives square cells), numbered 1-12 left to right, top to bottom. **Changed by the owner after seeing `/grid`:** the first version had 8x6 = 48 cells, which were too small.
- **The settings file is the source of truth** (decided by the owner): `WATCHDOG_GUARD_IGNORE_CELLS`, for example `9,10,17-20`. Empty (or missing) means nothing is ignored. Numbers and ranges, separated by commas, spaces allowed.
- **`/ignore` edits the file:** it rewrites only that line (or adds it), keeping every other line, comment and the order exactly as they are. It writes a temporary file in the same folder, keeps mode 600, then renames it over the original, so a power cut mid-write can't damage the file.
- **Hand edits work too:** the bot re-reads the setting at start-up and on every `/guard`, `/ignore` and `/grid`. A hand edit therefore applies the next time one of those runs.
- **A bad value in the file** (for example `9,foo` or cell `99`): the bot keeps the last valid list (empty if there's none yet) and tells the owner in the reply to the command that read it (or in the back-online message at start-up). It doesn't stop the service, because `/ignore` itself writes this line.
- `/grid` draws thin grid lines and each cell's number. **Decided by the owner:** ignored cells get a translucent light red tint, so the photo still shows through.

### Remembering guard mode

- A small state file, `~/.local/state/mamaev-watchdog/state.json`, holds `guarding` (true or false) and `last_seen` (the time the bot last confirmed it was running). Written atomically, like the settings file.
- Guard mode is a remembered mode, not a setting, so it lives here, not in the settings file. The bot never rewrites the settings file on `/guard` or `/rest`.
- On start-up the bot restores guard mode. If it was guarding, it starts the camera and detection again (after the start delay).
- **Resting is the default** (decided by the owner): if the state file is missing, unreadable or damaged, the bot starts resting and says so in the back-online message (below), so the owner knows something went wrong and can send `/guard` again.
- The state file also keeps the recent camera-freeze restarts (times), for the 3-in-15-minutes rule.
- `last_seen` is updated every 60 seconds while the bot runs.

### Back-online messages

- **Every bot start** sends the owner a message, for example: `Hello, I'm back online. I was offline from 21:03 to 21:15 (about 12 minutes). Guard mode is on.` With no state file (first run): `Hello, I'm online. Guard mode is off.` With a damaged or unreadable state file: `Hello, I'm back online. I couldn't read my saved guard mode, so I'm resting. Send /guard to start guarding again.` After a camera freeze, `Restarted after the camera froze.` is added. Settings warnings (such as a bad ignore list) are added to this message. Deploys send it too (decided by the owner: every time).
- **Internet recovery** while the bot kept running: when Telegram becomes reachable again after being unreachable (the existing `TelegramHealth` "down" state), the bot sends `Back online after 8 minutes without internet. Guard mode is on.` Motion bursts that happened during the outage are lost. The message says so if any were detected: `Motion was detected 2 times while offline.`
- If sending the message fails, the bot logs it and tries again with the next heartbeat probe that succeeds.

### Eyes

- **New look, "stern"** (chosen by the owner from a working prototype): a lowered upper lid with a heavy brow bar above, 10 rows. Left half (mirrored like the other shapes):
  ```
  "  =================",
  "                   ",
  "   _..----'''''''''",
  "  /~~~~~~~~~~~~~~~~",
  " /~~~~~~~~~~~~~~~~~",
  "<~~~~~~~~~~~~~~~~~~",
  " \\~~~~~~~~~~~~~~~~~",
  "  '.~~~~~~~~~~~~~~~",
  "   '-._~~~~~~~~~~~~",
  "       ''--..______",
  ```
  Drawn with iris radius about 4.4 and pupil about 2.2. Blinks use a stern half-blink in the same style.
- **While guarding:**
  - The eyes use the stern look, in the normal eye colour.
  - The pupils sweep slowly left and right, like a guard surveying the room.
  - Blinks come every 6-12 seconds.
  - The eyes never fall asleep while guarding. The 10-minute sleep only applies while resting.
- **`/guard`:** a short "getting serious" animation: the brow drops and the lids lower into the stern look.
- **`/rest`:** relax back to the normal open eyes with a blink, then normal idle (sleep after 10 minutes without commands as before).
- **Motion** (decided by the owner: the eyes seriously watch the sector where motion is): on the first motion the pupils snap towards it, then the photo flash. While motion continues, during the burst and the quiet period after it, the stern eyes keep staring at the latest motion sector, moving there on every check that finds motion (up to twice a second). About 3 seconds after the last motion event, they go back to the slow scan.
- **Other reactions** (`/photo`, `/help`, unknown, stranger) play as today, then return to the stern look while guarding.
- **No internet while guarding** (decided by the owner): the eyes keep the stern look, the scan and the reactions (motion detection is still running), and show a **big red exclamation mark** above the eyes, drawn over several rows in the overlay area, in the error colour, so it's noticeable from across the room. It means alerts can't reach the owner right now. When the internet is back, the `!` disappears.
- **The bot not running** (no status for 15 seconds) still shows red `X X`, guarding or not. **No internet while resting** also stays red `X X`, as today.
- So in the "no internet while guarding" state, events (motion, guard, rest and the others) still reach the eyes and play. The existing rule that events are dropped while the eyes show "down" applies only to the red `X X` states.
- The overlay needs its own colour, separate from the eye colour (a red `!` above eyes in the normal colour). The `Scene` gains an overlay colour role for this.
- **Protocol additions** (old eyes ignore unknown messages, so this stays compatible):
  - events `guard`, `rest`, `grid`, `ignore` (`grid` plays the `/photo` reaction, `ignore` a short nod: a blink);
  - `{"type": "event", "name": "motion", "x": 0.0-1.0, "y": 0.0-1.0, "burst": true | false}`, the centre of the changed cells (0,0 = top-left of the camera picture), sent on **every check that finds motion**, not only on a burst. `burst` is true for the check that starts a burst (the eyes play the flash), false for the following ones (the eyes just follow);
  - `status` gains `"guarding": true | false`, so the eyes show the right look after either program restarts.
- **Changed in the room test:** the gaze is mirrored. Motion on the right of the camera picture is on the screen's left as seen from the room, so the pupils move to the screen's left to look at the person. The unmirrored first version made the eyes look away.

### Settings (in `watchdog.env`)

| Setting | Default | Bad value at start-up |
| --- | --- | --- |
| `WATCHDOG_GUARD_CHECK_SECONDS` | `0.5` | Stops the service with a config error (exit 2), like the other bot settings. Must be a number from 0.2 to 60. |
| `WATCHDOG_GUARD_SENSITIVITY` | `medium` | Same: one of `low`, `medium`, `high`. |
| `WATCHDOG_GUARD_IGNORE_CELLS` | empty | Kept as the last valid list (empty at start-up), owner warned. Never stops the service. |

All three are added to `deploy/watchdog.env.example` with comments.

### Performance

- Guarding should stay under about 15% of one core on the Pi 3, including the camera pipeline. Detection works on a small frame (for example the camera's low-resolution stream). The camera may run at a low frame rate while guarding.

## Left to the builder

- The detection algorithm within the rules above: reference frame strategy, pixel difference threshold, frame size, how a "light change" is recognised.
- How the camera manager is structured, as long as there's one owner and `/photo` works in both states.
- Album sending details, grid drawing style, and exact eye keyframes within the descriptions above.
- How guard state and `last_seen` are written, as long as writes are atomic.
- Test approach. Detection and grid logic should be testable on the Mac with synthetic frames (arrays), the settings-file editing with temp files, and the camera manager with a fake camera.
- README: commands, settings, the grid, guard mode after restarts, back-online messages, troubleshooting (false alarms, no alerts).

## Open checks during the build

1. Room test with the owner, day and night: walking in through the door triggers a burst within about 2 seconds. Switching the lamp on and off doesn't. Tune the sensitivity thresholds.
2. CPU while guarding on the Pi 3.
3. Album arrives with 3 photos and the right caption. The quiet period holds while someone keeps moving, and a new burst comes after a minute of stillness.
4. `/ignore` round trip: the settings file keeps every other line and its permissions; `/grid` shows the ignored cells.
5. Restart into guard mode (deploy and a reboot): the back-online message arrives with guard mode on, and detection starts again.
6. The stern eyes, the scan and the look towards motion on the real screen.

## Changes from the room test (2026-12-14)

Decided by the owner while testing on the real screen:

- **Grid:** 4 x 3 = 12 cells instead of 8 x 6, and ignored cells get a translucent light red tint.
- **Eye direction:** the gaze is mirrored left to right so the eyes look towards the person, and the pupils may go partly under the lids so they can look up and down.
- **Angry guarding look** instead of the stern one: thin brows angled sharply down to the middle, eyes squeezed narrower towards the centre, small focused pupils (iris 3.4, pupil 1.5). The right eye is drawn as the mirror image of the left.
- **Pupils react to light** like real ones: full size at 100 lux or darker (the owner's dark room is about 63 lux), half size at 300 lux or brighter (the lamp is about 275 lux; re-tuned from 1000 after measuring), both settings in the settings file (`WATCHDOG_EYES_PUPIL_DARK_LUX`, `WATCHDOG_EYES_PUPIL_BRIGHT_LUX`), smooth on a log scale in between, adjusting over about a second. The bot sends the latest light reading from the camera in the status heartbeat (`"lux"`). In guard mode the reading is live. While resting, the camera is off, so the size changes only when a photo is taken (`/photo` or `/grid`) and stays until the next reading (decided by the owner). After seeing the change was too subtle, the owner also asked for the **iris to shrink** too: in bright light the pupil goes to 40% and the iris to 70% of full size (settings `WATCHDOG_EYES_PUPIL_BRIGHT_SIZE`, `WATCHDOG_EYES_IRIS_BRIGHT_SIZE`), the pupil never shrinks below one character, and noticeable light changes (20% or more) reach the eyes straight away instead of at the next heartbeat.
- **Short outages aren't announced** (decided by the owner): if the bot was offline for less than 1 minute (a deploy or a quick restart), or the internet was down for less than 1 minute, no message is sent. The message still goes out, however short the gap, when the saved mode couldn't be read, the camera froze, guard mode was paused, there's a settings warning, it's the first start, or motion was missed while offline.
- **Reboots are always announced** (decided by the owner): the state file keeps the Pi's boot ID (`/proc/sys/kernel/random/boot_id`). If it changed, the Pi itself rebooted (for example after a power cut), and the back-online message is sent however short the gap, ending with `The Pi restarted.` Deploys and bot-only restarts keep the boot ID and stay quiet when under 1 minute.
- **The watchdog's name** (decided by the owner): `WATCHDOG_NAME` in the settings file (default `Watchdog`, 1-32 characters), changed with `/rename <name>`, which saves it to the settings file, uses it straight away and sets the bot's Telegram display name (a refusal from Telegram is reported, the name still applies). The name replaces "I", "the bot" and "the Pi" in messages: back-online (`Hello, <name> is back online...`, `<name> restarted.`), internet recovery, stranger alerts, motion album captions and the help header.

## Results of the open checks (2026-12-15)

1. **Room test:** walking in sends a 3-photo album; switching the lamp on and off doesn't. With guard mode on, the dark room reads about 63 lux and the lamp about 275 lux.
2. **CPU:** about 8% of one core for the bot while guarding (eyes about 3-4%).
3. **Album and quiet period:** albums arrive with 3 photos and the caption; keeping moving gives no second album until a minute of stillness (confirmed by the owner).
4. **`/ignore` and `/grid`:** round trip works with the 4x3 grid and the red tint; other settings lines are kept.
5. **Restarts:** deploys and a reboot while guarding come back guarding; the reboot message says the watchdog restarted; short deploys stay quiet.
6. **Eyes:** the angry look follows motion left, right, up and down; pupils and iris shrink with the lamp on, in guard mode live and in rest mode after `/photo`.

## SD card wear changes (2026-12-15, decided by the owner)

These replace the earlier `last_seen` and "short outage" rules above:

- **No offline times are stored anywhere.** `last_seen` is removed (older state files that still have it load fine). Messages don't say when or how long the watchdog was offline.
- **The state file is written only when something changes:** `/guard` or `/rest` changing the mode, a camera freeze, guard mode being paused, a damaged or missing file, or a new boot ID (once per boot). Resuming the same mode after a restart writes nothing.
- **Start-up message:** a new boot ID (the Pi rebooted) always sends `Hello, <name> restarted and is back online. Guard mode is on/off.` A bot-only restart on the same boot is quiet unless the camera froze, guard mode was paused, the saved mode couldn't be read, a setting is wrong, or it's the first start.
- **Internet recovery** messages keep their duration (measured in memory while running, not stored) and the 1-minute quiet rule.
- **Eyes log to the system journal** (RAM, `journalctl -t mamaev-eyes`) instead of a file on the SD card, using `WATCHDOG_LOG_LEVEL`.
- **`setup-pi.sh`** turns off the daily `man-db` job and makes `apt-daily` and `apt-daily-upgrade` weekly. Measured before: about 144 KiB/minute written while resting, of which the once-a-minute state save was about 44 KiB/minute.

## Owner decision: /grid folded into /ignore (2026-12-15)

`/ignore` on its own now sends the grid photo (numbered cells, ignored cells shaded), captioned with the ignored cells and a reminder of how to change them. `/grid` is removed and gets "Unknown command". `/ignore` with cells works as before. If the camera fails, `/ignore` on its own replies with the list as text and "Photo failed: camera error."

