# Watchdog tamper alert: camera covered or blinded

Date: 2026-12-15
Status: approved by the owner on 2026-12-15

## Intent

Guard mode can be quietly defeated today. A sudden whole-picture change counts as a light change: the motion detector pauses for 3 s, then takes the new picture as its reference. Cover the lens, hold a torch to it or turn the camera to a wall, and after 3 s the blocked picture is the new "normal". Nothing moves after that, so no alert ever comes.

The owner wants a Telegram alert when the camera can't see the room while guarding, and a second message when it can see again. Guard mode must not be blindable without the owner knowing.

## Goals

- While guarding, if the camera can't see the room for about 10 s, send one alert with a photo of what the camera sees.
- When the room is visible again for about 5 s, send one "can see again" message with a photo. Whoever blocked the camera may still be in view.
- Catch: a hand or cloth over the lens, a close blank wall or ceiling (camera turned), a torch held at the lens, and a camera turned to face a different view. A person lingering close in view counts too (owner's choice).
- Survive restarts: guard resuming with the lens already covered must still alert.
- The eyes show it: a slow searching look while the camera is blind.

## Non-goals

- Alerts on sudden light changes (lamp on or off). The owner chose this explicitly (option A): motion catches the person, and light-change alerts would be noisy.
- Detecting a torch from across the room. The probe showed the camera still sees the room and the person holding the torch, so the normal motion burst covers it.
- Tamper checks in rest mode (the camera is off).
- Settings for the thresholds. They're constants, tuned on real frames. They can become settings later if the owner asks.

## Anti-goals

- False alarms from night falling, room lights switching, sunlight moving or furniture being moved.
- Repeated alerts while the camera stays blocked.
- Any new SD card writes.
- Breaking or delaying motion detection or `/photo`.

## Constraints

- Raspberry Pi 3, guard loop checks a 160x120 greyscale lores frame every 0.5 s (`WATCHDOG_GUARD_CHECK_SECONDS`). The new check runs on that same frame: no extra camera calls except the alert photos.
- Pure numpy, testable on a Mac with synthetic frames, like `motion.py`.
- No disk writes: the scene map lives in RAM only. Logs go to the journal.
- The repo rules in `AGENTS.md` apply (owner's private chat only, no personal names, test-first).

## Evidence: the probe (2026-12-15)

A throwaway script recorded lores frames on the Pi in each situation. "Detail" is the mean absolute difference between neighbouring pixels, averaged over both directions. "Scene" is the normalised cross-correlation of edge maps (40x30 block means, then neighbour differences) against a saved picture of the room.

| Situation | Detail | Scene vs lit room | Scene vs dark room |
|---|---|---|---|
| Room, lights on | 3.2-3.5 | 0.96-1.00 | 0.83-0.86 |
| Room, fully dark (IR LEDs) | 4.1-4.2 | 0.83-0.86 | 0.92-1.00 |
| Hand over lens, lit or dark | 0.13-0.55 | -0.17-0.12 | -0.09-(-0.01) |
| Blank wall, close | 0.42-0.44 | 0.13-0.20 | 0.01-0.06 |
| Torch at the lens, lit or dark | 0.06-2.8 | -0.09-0.11 | -0.08-0.09 |
| Torch from 2-3 m, person in view | 3.4-4.7 | 0.09-0.56 | 0.15-0.52 |

Night is not blind: with the IR LEDs a dark room has more detail than a lit one. A hand and a wall are flat. A close torch is not flat (the camera adapts within about 5 s and shows the torch in detail), but it's nothing like the saved scene.

## Approaches

1. **Flat picture check only:** blind when detail stays below a threshold. Simple and needs no saved picture, but misses a torch at the lens and a camera turned to another detailed view.
2. **Scene check:** keep a small edge map of the room, taken when guarding becomes active; blind when the current picture stays unlike it. Catches all four cases. Needs the map to follow slow, legitimate changes.
3. **Scene check plus the flat check as a backup.** Picked by the owner. The flat check covers the one gap of approach 2: after a restart the map is taken fresh, and if the lens is already covered the covered picture would become "normal". A flat picture never becomes the map, and a flat picture counts as blind even without a map.

Saving the map to disk was considered and dropped: one write per guard start, and still wrong if the room changed while the Pi was off.

## Design

### Blind or not, per frame

A new pure-numpy module (suggested `tamper.py`, class `SceneWatch`) looks at every guard frame and decides "blind" or "sees":

- **Flat:** detail below **1.2** (normal room 3.2 or more, blocked 0.6 or less). Measured over the whole picture.
- **Scene lost:** edge-map similarity to the scene map below **0.5** (day/night stays at 0.83 or more, blocked cases 0.2 or less). A person or object filling a large part of the picture also scores below 0.5 (0.09-0.56 in the probe). The owner chose to accept that (option A, 2026-12-15): anyone lingering close in view for 10 s while guarding also gets this alert, on top of the motion burst. The photo shows which it is. Ignored grid cells (`WATCHDOG_GUARD_IGNORE_CELLS`) are left out of the comparison, so a TV or window there doesn't count. If every cell is ignored, only the flat check runs.
- Blind = flat, or scene lost. With no map yet, only flat counts.

### The scene map

- Taken from the first non-flat frame once guarding is active (after the existing 10 s start delay, once nobody is in front of the camera), and again after every guard start or resume.
- A flat frame is never taken as the map.
- It follows slow changes: when the picture matches the map well (similarity 0.8 or more) and there's been no motion for 60 s, the map is refreshed from the current frame, at most once a minute. A moved chair or sunlight drifting across the room can't add up to a false alarm. A blocked picture never matches well, so it never refreshes the map.
- In RAM only. Lost on restart by design (the flat check covers that case).
- `/guard` while already guarding retakes the map from the next non-flat frame and clears any blind state (builder's call). It replies "Already guarding. Taking a new picture of the room in 10 seconds." (changed after the final review, see below) This is the fix when the owner re-aims the camera on purpose, or the map was taken from a bad frame. A blind state never clears by itself onto a new view, because a steady torch or cover would then become "normal".

### When to alert

- Blind continuously for **10 s**: one alert. No repeats while it stays blind.
- After an alert, seeing continuously for **5 s**: one "can see again" message. Then the cycle can start again.
- Blind spells shorter than 10 s send nothing (a hand wave, a person walking right past the lens).
- If the owner switches to rest mode while blind, nothing more is sent.

### Messages

Both use the watchdog name and the same time format as motion alerts, sent to the owner's private chat as a photo with a caption:

- `{name}: can't see the room, something is blocking the view or blinding the camera, {time}`
- `{name}: can see the room again, {time}`

The photo is one normal capture through `CameraManager`, like a burst photo. If the photo capture fails, the caption is sent as a plain text message instead.

### Telegram down (my calls)

- A blind alert that can't be sent still starts the cycle: the watch counts as "alerted", so a later "can see again" is expected.
- When Telegram comes back (the existing `on_probe_ok` path) and the camera is **still blind**, the blind alert is sent then, late, with a fresh photo. The back-online message doesn't mention it, so nothing says "was blocked" in the past tense while it still is.
- If the camera **saw again** before Telegram came back, the missed blind spell counts as missed, kept separately from missed motion. The back-online message and the missed-events notice mention it in the existing style, for example "The camera was blocked 1 time while offline." No "can see again" message is sent for it.
- A "can see again" message that fails to send is dropped.

### Eyes

The bot tells the eyes whether the camera is blind through the existing status message (a new boolean field), so a restarted eyes process picks it up within one heartbeat. It's also sent at once when it changes. Normal guarding already sweeps slowly left and right, so the blind look must differ (builder's call): the angry eyes dart quickly between random points, up and down as well as sideways, about every 0.6 s, with a big "?" overlay in the overlay colour (the same mechanism as the red "!" for no Telegram). If Telegram is also down, the "!" wins. Back to the normal guarding look when the camera sees again.

### Interaction with motion detection

The motion detector is unchanged. Covering and uncovering already count as light changes, so they don't send motion bursts. The tamper check runs after the motion check on the same frame. While a burst is being captured, the tamper check doesn't run.

### Logs

One info line when the camera goes blind (with the detail and similarity numbers that triggered it) and one when it sees again. No per-frame logging above debug.

## Left to the builder

- Module, class and function names, and how the state machine is laid out.
- The exact edge-map maths, as long as it matches the probe definitions above (40x30 block means of the 160x120 frame, neighbour differences, normalised cross-correlation).
- How the ignored-cell mask maps onto the 40x30 grid.
- Wording of the missed-blind sentence in the back-online and missed-events messages, following the existing style.
- The exact darting timing and the "?" art.
- README and `AGENTS.md` updates, in the existing style: a short "Tamper alert" part in the guard mode section.

## Changes after the final review (2026-12-15)

- The scene map is only taken when nobody has moved in view for 3 s, and `/guard` while guarding waits 10 s (the start delay) before taking it. Without this, a person in view when the map was taken (the owner still leaving, or standing at the camera after re-aiming it) made the empty room look "lost": a false alert that never cleared.
- When the camera comes back after the 30 s error retry, the blind and clear timers start again, so a bad frame before the gap and one after it can't add up to an instant alert.
- Minor fixes (owner asked for them on 2026-12-15): edges touching an ignored cell are left out of the comparison; a watched area too plain to compare (detail below 1.2 over the watched cells) uses the flat check only; un-ignoring a cell retakes the map; a "can see again" during a late blind alert is sent right after it, in order; and the late alert runs in its own task so a slow camera can't hold up the heartbeat.

## Owner decision: wording without "room" (2026-12-15)

The watchdog may not be set up in a room, so the messages talk about the camera view instead:

- `{name}: camera view blocked, something is covering or blinding the camera, {time}` (was "can't see the room, something is blocking the view or blinding the camera")
- `{name}: camera view clear again, {time}` (was "can see the room again")
- `/status`: `Guard: on, camera view clear` or `on, camera view blocked`
- Snooze summary: `The camera view is still blocked.`
- `/guard` while guarding: `Already guarding. Taking a new reference picture in 10 seconds.`

