# Watchdog alert buttons

Date: 2026-12-15
Status: approved by the owner on 2026-12-15 ("go ahead with the four buttons"; the owner skipped the questions, so the calls below are the builder's)

## Intent

Act on an alert in one tap instead of typing a command. Four buttons: Rest, Status (the earlier "New photo": `/status` replaced `/photo`), Snooze 15 min, Ignore this area.

## Design (builder's calls)

### Where the buttons go

- **Motion:** the album of 3 photos can't carry buttons (a Telegram limit), so a short message follows it: `Motion in cell 7.`, with the buttons `[Rest] [Status]` and `[Snooze 15 min] [Ignore cell 7]`. The cell is the grid cell (1-12, as in the grid photo `/ignore` sends) holding the centre of the motion that started the burst.
- **Tamper "can't see the room":** the buttons go on the photo itself: `[Rest] [Status]` and `[Snooze 15 min]`. No Ignore: tamper is about the whole picture.
- **Text fallbacks** (a tamper alert without a photo) get the same buttons. "Can see again", health and other messages get none.

### What each button does

- **Rest:** exactly `/rest`, with its reply and eyes reaction.
- **Status:** exactly `/status` (photo with the status caption), with its eyes reaction.
- **Snooze 15 min:** guard keeps running, but motion and tamper alerts aren't sent for 15 minutes. Reply: `Snoozed until 17:15. Guard is still on.` Pressing it again restarts the 15 minutes. When it ends, one message: `Snooze over. Held back: 2 motion alerts, 1 camera blocked.` (or `Snooze over. Nothing happened.`). Resting (`/rest` or the button) ends a snooze quietly, and so does a bot restart (snooze lives in RAM). Pressing Snooze while resting replies `Not guarding, nothing to snooze.` Health alerts and "can see again" are never snoozed. Snoozed alerts count as delivered, not as missed.
- **Ignore cell N:** adds cell N to the ignore list (the same settings line `/ignore` edits, atomically), and replies like `/ignore`: `Ignoring cells: 4, 7.` Already ignored: the same reply, no write.

### Behaviour details

- Every button tap is answered at once (the small Telegram toast stops spinning), then the reply arrives like a command reply.
- Buttons are owner-only, private chat only: taps go through the same `access_guard` as messages. The bot asks Telegram for button taps too (`allowed_updates` gets `callback_query`).
- Button data: `rest`, `status`, `snooze`, `ignore:<1-12>`. Anything else is answered with `Unknown button.` and ignored.
- Buttons on old alerts keep working (they hold no state besides the cell number).

## Non-goals

- A `/snooze` command or a configurable snooze length (not asked).
- Removing buttons from old alerts after use.
- New SD card writes beyond what `/ignore` already does.

## Changes after the final review (2026-12-15)

- Buttons on old alerts: Telegram can send the tapped alert as inaccessible, with no message to reply to. Replies then go straight to the chat, so Rest, Status and Ignore still answer.
- Pressing Snooze again restarts the 15 minutes but keeps what was already held back.
- A "can't see the room" alert held back by a snooze also holds back its "can see again". If the camera is still blind when the snooze ends, the summary adds "The camera still can't see the room." (no new alert would come while it stays blind).
- Minor fixes (owner asked for them on 2026-12-15): the motion cell is now the watched cell with the most change, not the cell under the centre of all motion (which could be a quiet or ignored cell between two movements); resting ends a snooze before the camera stops; a snooze summary Telegram refuses waits for the next good probe; the Ignore button keeps the "invalid ignore line" warning; the snooze timer is cancelled on shutdown.
- Owner decision (2026-12-15): the snooze length is a setting, `WATCHDOG_SNOOZE_MINUTES` (default 15, 1 to 1440). The button label shows it, for example `Snooze 30 min`.
