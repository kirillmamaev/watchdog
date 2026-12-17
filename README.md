# Watchdog

A home-made security camera on a Raspberry Pi, run entirely from your Telegram chat.

Point a Pi camera at a door, a room or a garage. Send `/status` to see what it sees. Leave it on guard while you're out: when something moves, a burst of photos lands in your chat within seconds, and if someone covers or blinds the camera, you hear about that too. There's no cloud service, no app to install and no port open to the internet. The Pi talks only to Telegram, and only your Telegram account can talk to it.

## What it does

- **Photos on demand.** `/status` replies with a fresh photo, in colour by day and in black and white at night with IR lights, captioned with how the Pi is doing.
- **Guard mode.** Motion sends 3 photos as one album, then it stays quiet until things have been still for a minute. Parts of the picture that always move, like a TV or a window, can be ignored.
- **Tamper alert.** A covered lens, a torch shone at it or a camera turned away sends its own alert.
- **Buttons on alerts:** Rest, Status and Snooze 15 min, plus Ignore this cell on motion alerts.
- **Pi health.** It tells you when the power supply is too weak, the Pi runs hot, the disk fills up or the SD card fails, and again when it's fixed.
- **Back online.** After an internet outage it says what happened while it couldn't reach you.
- **Private by design.** Only your private chat gets replies. Strangers who message the bot get nothing, and you're told they tried.
- **Gentle on the SD card.** No scheduled writes, and logs and photos stay in memory.
- **Eyes on a screen (optional).** With a screen attached, the Pi shows a pair of animated ASCII eyes that react to commands, sleep when nothing happens and watch for motion while guarding.

## What it looks like

```
You:       /guard
Watchdog:  Guarding. Watching for motion in 10 seconds.

Watchdog:  [3 photos] Front Door: motion detected, 16 Dec 2026 20:58:40
           Motion in cell 7.
           [Rest] [Status] [Snooze 15 min] [Ignore cell 7]

You:       /status
Watchdog:  [photo] Front Door status, 16 Dec 2026 21:10:02
           Guard: on, camera view clear
           Telegram: OK
           Power: OK
           CPU: 52°C, 1200 MHz
           Disk: 24 GB free, memory 640 MB free
           Up: 2 d 5 h
           Light: 310 lux, day photo
           Last motion: 20:58:40
           Problems: none
```

## How it works

A Python bot runs on the Pi as a systemd service. It asks Telegram for new messages, so nothing on the internet can connect to the Pi. The camera checks for motion twice a second on small frames held in memory. A second program draws the eyes on the Pi's screen. A setup script on your computer asks a few questions and sets up the Pi over SSH.

This README takes you from a blank SD card to a working bot. Follow the Quick start top to bottom; the rest is reference.

## What you need

The reference build, which the watchdog is tested on:

- Raspberry Pi 3 Model B (1 GB RAM)
- OV5647 camera (Camera Module v1), NoIR version, with 2 IR LED boards that switch on in the dark
- Small 1280x720 HDMI screen, mounted upside down (optional)
- 32 GB A1 or A2 microSD card from a good brand
- 5V 2.5A power supply

Other hardware should work, but isn't tested:

- **Other Pi models** that run 64-bit Raspberry Pi OS Lite, such as a Pi 4, Pi 5 or Zero 2 W. The Pi 5 and Zero 2 W need the narrower camera cable.
- **Other Raspberry Pi cameras**, such as a Camera Module 2 or 3. The camera tool (see "Camera setup") picks the right tuning file for them.
- **No IR lights:** night photos may come out black. The camera tool can switch on a long exposure for night photos.
- **Any screen, or none.** Setup asks about the screen. Without one, the Pi skips the console and display settings and runs no eyes.

On your computer you need a terminal with `bash`, `ssh`, `scp` and `rsync`. macOS and Linux have them. **On Windows, use [WSL](https://learn.microsoft.com/windows/wsl/install)** and run every command in this README in the WSL terminal. Raspberry Pi Imager runs on Windows itself.

## Quick start

### 1. Write the SD card

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) on your computer.

1. **Device:** your Pi model, such as Raspberry Pi 3.
2. **OS:** Raspberry Pi OS (other) > **Raspberry Pi OS Lite (64-bit)**, the Trixie version. Lite has no desktop, which leaves the RAM and CPU for the watchdog.
3. **Storage:** the SD card. It will be wiped.
4. Click **Next** > **Edit Settings**:
   - **General:** hostname `watchdog`, a username of your choice and a password you'll remember (`sudo` needs it), Wi-Fi name, password and country (the Pi 3 only sees 2.4 GHz networks), time zone and keyboard layout.
   - **Services:** turn on SSH, choose **Allow public-key authentication only**, and paste the contents of `~/.ssh/watchdog_ed25519.pub` (create it in step 2 first).
5. Click **Save**, then **Yes** to apply the settings. If you skip this, the Pi boots with no user and no SSH.

**On Windows:** if writing fails with "Error writing to storage device", Windows Defender's Controlled Folder Access is blocking Imager. Allow `C:\Program Files\Raspberry Pi Ltd\Imager\rpi-imager.exe` under Windows Security > Virus & threat protection > Ransomware protection > Allow an app through Controlled folder access. When writing finishes, click **Cancel** if Windows offers to format the card.

### 2. SSH key

The setup script connects to the Pi with an SSH key and never asks for a password to log in. Create a key for the Pi if you don't have one:

```sh
ssh-keygen -t ed25519 -f ~/.ssh/watchdog_ed25519 -C watchdog
```

A passphrase is a good idea: it protects the key if someone copies it. Leave it empty if you don't want one.

Add this to `~/.ssh/config`:

```
# SSH for Raspberry Pi Watchdog
Host watchdog.lan
    HostName watchdog.lan
    User <your-pi-user>
    IdentityFile ~/.ssh/watchdog_ed25519
    IdentitiesOnly yes
    AddKeysToAgent yes
    UseKeychain yes
```

- **`watchdog.lan` is the default Pi address** everywhere in this README and in the scripts. It works if your router gives local names a `.lan` suffix. If it doesn't, keep `Host watchdog.lan` and change `HostName` to an address that works, such as `watchdog.local` or the Pi's IP address (for example `192.168.1.50`). Or use another address and give it to setup when it asks (it's saved as `WATCHDOG_HOST` in `watchdog.local.env`, see "Your setup answers"). In the commands below, use your address in place of `watchdog.lan`.
- **`UseKeychain yes`** is for macOS: it keeps the passphrase in the Keychain, so you type it once. On Linux and WSL, leave that line out and run `ssh-add ~/.ssh/watchdog_ed25519` once per session instead.
- **IPv6 address?** The scripts don't accept a `:` in the address. Put the IPv6 address in `HostName` and use the `Host` name.

Put the card in the Pi and power it on. The first boot takes 3-5 minutes. Then connect once by hand:

```sh
ssh watchdog.lan
```

Answer `yes` to trust the Pi's host key, and type your key's passphrase if it asks. Do this before running setup: setup connects without asking questions, so it can't accept a new host key or ask for a passphrase.

- **Can't find the Pi?** Run `arp -a` or check your router's device list. Raspberry Pi 3 addresses start with `b8:27:eb`. Connect with `ssh <your-pi-user>@<ip> -i ~/.ssh/watchdog_ed25519`.
- **"Host key verification failed" after a reinstall?** The Pi has a new identity. Clear the old one with `ssh-keygen -R watchdog.lan`.

**Adding a key to a Pi that's already set up** (a new computer, or a new key):

- If the Pi still allows password logins: `ssh-copy-id -i ~/.ssh/watchdog_ed25519.pub <your-pi-user>@watchdog.lan`.
- Once setup has turned on key-only SSH, passwords no longer work. From a computer whose key already works, add the new public key: `ssh watchdog.lan 'cat >> ~/.ssh/authorized_keys' < new_key.pub`. Or edit `~/.ssh/authorized_keys` on the Pi with a keyboard and screen.

### 3. Update the OS

On the Pi:

```sh
sudo apt update && sudo apt full-upgrade -y && sudo reboot
```

The first upgrade can take 10-30 minutes on a Pi 3. Don't power it off during the upgrade.

### 4. Create the Telegram bot

1. In Telegram, message [@BotFather](https://t.me/BotFather) and send `/newbot`. Pick a name and a username. BotFather replies with a **token**.
2. In BotFather, send `/setjoingroups`, pick your bot, choose **Disable**. Nobody can then add it to a group.
3. Message [@userinfobot](https://t.me/userinfobot) to get your numeric **user ID**.

The token is a password for your bot. Never commit it, and never paste it into chats.

### 5. Run the setup script

Get the code on your computer: on GitHub, click **Code** > **Download ZIP** and unzip it, or clone it with `git clone https://github.com/kirillmamaev/watchdog.git`. Then run the setup script from that folder:

```sh
cd watchdog        # or the unzipped folder, such as watchdog-main
scripts/setup.sh
```

It asks a few questions, each with its default in brackets. Press Enter to keep the default.

1. **Pi address** (default `watchdog.lan`). It checks it can connect with your key, and stops with a pointer to "SSH key" above if it can't.
2. **Is there a screen on the Pi?** If yes: the connector (`HDMI-A-1`), resolution and refresh (`1280x720@60`), rotation (`0`, `90`, `180` or `270`, default `180`), console font face (`TerminusBold`) and size (`16x32`). It checks the eyes fit on the screen (see "Screen or no screen") and asks again if they don't.
3. It saves your answers in `watchdog.local.env` and prints them. That file holds no secrets.
4. It copies `setup-pi.sh` to the Pi and runs it with `sudo`. Type your Pi password once when asked. See "What setup-pi.sh does".
5. It runs `scripts/deploy.sh`: copies the code to the Pi, installs it and starts the bot service. On a first install, deploy creates the settings file on the Pi instead and stops before starting the bot.
6. If the Pi has no bot token or user ID yet, it asks for your **user ID** and your **token**. The token is hidden as you type. Both go straight to the settings file on the Pi over SSH: they're never shown, never put in a command line and never saved on your computer. Then it deploys again, which starts the bot.
7. **Set up the camera now?** Runs the camera tool on the Pi (see "Camera setup"). The default is yes on a first install and no when you run setup again, because the tool stops the bot while it runs.

It ends with `Done. Send /status to your bot in Telegram.` If `setup-pi.sh` printed `Reboot needed`, reboot the Pi first: `ssh -t watchdog.lan sudo reboot`. The `-t` lets `sudo` ask for your password.

Running setup again is safe: your saved answers are the defaults, and the Pi steps skip what's already done. Run it again to change the screen or the address.

## Your setup answers

Setup saves its answers in `watchdog.local.env` in the repo root. It's git-ignored and holds no secrets: the bot token and user ID never go in it. `scripts/deploy.sh` reads it too. `watchdog.local.env.example` lists the keys; you can copy it to `watchdog.local.env` and edit it by hand instead of running setup.

| Key | Default | What it is |
| --- | --- | --- |
| `WATCHDOG_HOST` | `watchdog.lan` | The Pi's SSH host name, address or `~/.ssh/config` alias |
| `WATCHDOG_SCREEN` | `yes` | `yes` or `no`: is there a screen for the eyes |
| `WATCHDOG_DISPLAY_CONNECTOR` | `HDMI-A-1` | The display connector |
| `WATCHDOG_DISPLAY_MODE` | `1280x720@60` | Resolution and refresh rate |
| `WATCHDOG_DISPLAY_ROTATE` | `180` | Screen rotation in degrees: `0`, `90`, `180` or `270` |
| `WATCHDOG_CONSOLE_FONTFACE` | `TerminusBold` | Console font face |
| `WATCHDOG_CONSOLE_FONTSIZE` | `16x32` | Console font size, `WIDTHxHEIGHT` in pixels |

`WATCHDOG_HOST` set in the environment wins over the file: `WATCHDOG_HOST=192.168.1.50 scripts/deploy.sh`.

## Screen or no screen

**With a screen,** the Pi logs in on the console at boot and runs the eyes there. The display settings go into `/boot/firmware/cmdline.txt` and `/etc/default/console-setup`.

The eyes need at least 77 columns and 17 rows of text. Setup works out the console size as the screen width and height divided by the font width and height (width and height swap for a rotation of 90 or 270). For example, 1280x720 with a 16x32 font gives 80x22, which fits. Turned by 90 degrees, the same screen gives 45x40, which doesn't: setup suggests a smaller font such as 8x16. To see the font sizes the Pi offers, run `ls /usr/share/consolefonts | grep Terminus` on the Pi.

**With no screen,** setup turns console auto-login off (it asks for a reboot), skips the display and font steps and doesn't start the eyes. Display settings from an earlier run stay but do nothing without a screen. Eyes already running on the console stop after the next reboot.

## Camera setup

The camera tool runs on the Pi. It needs no `sudo`. Setup offers it at the end, or run it any time (with your address in place of `watchdog.lan`):

```sh
ssh -t watchdog.lan '~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.camera_setup'
```

1. It stops the bot service, because only one program can use the camera. It starts it again at the end, also after an error or Ctrl-C.
2. It finds the camera model. No camera: it says so and stops (see "Camera not found" in Troubleshooting).
3. It asks whether the camera is a NoIR one (no infrared filter), lists the tuning files libcamera has for that sensor and suggests one, such as `ov5647_noir.json` or `imx708.json`. Type another name to override it. The name must end in `.json`; a name that isn't in the list is kept with a note, for your own tuning files.
4. It asks whether infrared lights light the view at night. If not, it suggests a long exposure for night photos (`WATCHDOG_NIGHT_LONG_EXPOSURE=yes`).
5. It measures the light twice: make the view as dark as it gets at night, press Enter, then as bright as it gets by day, and press Enter again. You can type a lux reading instead of measuring.
6. From the two readings it suggests the night threshold (their geometric mean) and the eyes' dark and bright light levels, rounded to 10s. If the two readings are too close, it leaves the light levels alone.
7. It shows each change as `old -> new`, then saves them all if you say yes, one line each in the settings file. Values that are the same number (`120.0` and `120`), or a setting left unset whose default is the suggestion, aren't changes. With no changes it says `Nothing to change.` and leaves the file alone.

**Worked example** (the reference build, a dark room with the IR LEDs on, then a lamp on): readings of about 60 and 251 lux give a night threshold of `120`, and eye light levels of `100` and `300`. Those are the defaults.

| Setting | Default | What it does |
| --- | --- | --- |
| `WATCHDOG_CAMERA_TUNING` | `ov5647_noir.json` | Tuning file name for your camera, such as `imx708.json` for a Camera Module 3 |
| `WATCHDOG_NIGHT_LONG_EXPOSURE` | `no` | `yes` uses a long exposure for night photos, for cameras without IR lights whose night photos come out black |
| `WATCHDOG_NIGHT_LUX_THRESHOLD` | `120` | Light level (lux) below which photos use night mode |

### Calibrate by hand

The bot picks night mode when the light level is below `WATCHDOG_NIGHT_LUX_THRESHOLD`. To read the light level where your Pi is, without the camera tool, stop the service and run:

```sh
systemctl --user stop mamaev-watchdog
~/mamaev-watchdog/.venv/bin/python -m mamaev_watchdog.measure
systemctl --user start mamaev-watchdog
```

`measure` reads the threshold and the tuning file from the settings file, prints the light readings and the mode the bot would pick.

Measure in daylight, with the lights on at night, and with the lights off. Set the threshold between the dark reading and the lowest lit reading.

On the reference build (the IR LEDs always on), night mode only switches photos to black and white: the IR LEDs give enough light for the normal exposure. The IR boards' own light sensors only react to direct bright light, so normal indoor light never switches them off. Both boards are set to stay on.

## Setting up by hand

If you'd rather not use `scripts/setup.sh`, these are the same steps it runs.

### What setup-pi.sh does

From your computer, with a screen and the default display settings (use your address in place of `watchdog.lan`):

```sh
scp scripts/setup-pi.sh watchdog.lan:setup-pi.sh && ssh -t watchdog.lan 'sudo bash ~/setup-pi.sh'
```

For other settings, pass them through `env`. For example, a Pi with no screen, or a screen turned on its side:

```sh
ssh -t watchdog.lan 'sudo env SCREEN=no bash ~/setup-pi.sh'
ssh -t watchdog.lan 'sudo env DISPLAY_ROTATE=90 CONSOLE_FONTSIZE=8x16 bash ~/setup-pi.sh'
```

Its settings and defaults: `SCREEN=yes`, `DISPLAY_CONNECTOR=HDMI-A-1`, `DISPLAY_MODE=1280x720@60`, `DISPLAY_ROTATE=180`, `CONSOLE_FONTFACE=TerminusBold`, `CONSOLE_FONTSIZE=16x32`. Unlike setup, it doesn't check that the eyes fit. Remove `~/setup-pi.sh` from the Pi afterwards if you like.

The script is safe to run again. Each step prints `[ok]` (already done), `[changed]` or `[skip]`. It does this:

| Step | What and why |
| --- | --- |
| Packages | Installs `python3-picamera2` (camera library, only available from apt), `python3-venv` and `rsync`. |
| SSH | Keeps SSH on at boot. |
| Key-only SSH | Writes `/etc/ssh/sshd_config.d/10-key-only.conf`: no password logins, no root login. It refuses if you have no SSH key on the Pi, so you can't lock yourself out. |
| Linger | Lets the watchdog service start at boot without anyone logging in. |
| Auto-login | With a screen: logs the Pi user in on the screen at boot, so the eyes appear. Anyone with a keyboard at the Pi gets a shell, but `sudo` still needs the password. With no screen: turns auto-login off. |
| Fewer SD card writes | Turns off the daily `man-db` job and makes the package checks (`apt-daily`, `apt-daily-upgrade`) weekly. |
| Display | With a screen: adds `video=HDMI-A-1:1280x720@60,rotate=180` (from your settings) to `/boot/firmware/cmdline.txt`, replacing an older entry for the same connector. The default turns the picture upside down for a screen mounted that way. Skipped with no screen. |
| Font | With a screen: sets the console font (default Terminus Bold 16x32), so text is readable on a small screen. Skipped with no screen. |
| Camera | Lists the detected camera. |

Reboot if the script says so: `ssh -t watchdog.lan sudo reboot`.

<details>
<summary>The same steps as plain commands, with the default screen</summary>

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends python3-picamera2 python3-venv rsync
sudo systemctl enable --now ssh

sudo tee /etc/ssh/sshd_config.d/10-key-only.conf >/dev/null <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
PermitRootLogin no
EOF
sudo sshd -t && sudo systemctl restart ssh

sudo loginctl enable-linger "$USER"

sudo raspi-config nonint do_boot_behaviour B2   # console auto-login (B1 turns it off)

sudo cp /boot/firmware/cmdline.txt /boot/firmware/cmdline.txt.bak
sudo sed -i '1 s/$/ video=HDMI-A-1:1280x720@60,rotate=180/' /boot/firmware/cmdline.txt

sudo sed -i 's/^FONTFACE=.*/FONTFACE="TerminusBold"/; s/^FONTSIZE=.*/FONTSIZE="16x32"/' /etc/default/console-setup

rpicam-hello --list-cameras
sudo reboot
```

With no screen, skip the auto-login, `cmdline.txt` and font lines.

</details>

### Deploy

From the repo on your computer:

```sh
scripts/deploy.sh
```

It reads the host and screen from `watchdog.local.env` if it's there, else uses `watchdog.lan` with a screen. For another address or no screen without setup, copy `watchdog.local.env.example` to `watchdog.local.env` and edit it. Deploy never uses `sudo`.

The first run copies the code, installs it and creates `~/.config/mamaev-watchdog/watchdog.env` on the Pi from `deploy/watchdog.env.example`, then stops. Fill in your token and user ID on the Pi (with your address in place of `watchdog.lan`):

```sh
ssh -t watchdog.lan 'nano ~/.config/mamaev-watchdog/watchdog.env'
```

Then deploy again:

```sh
scripts/deploy.sh
```

It should print `Service: active`. Open your bot in Telegram and send `/status`.

Each deploy restarts the bot service and, with a screen, the eyes. With `WATCHDOG_SCREEN=no` it removes the eyes from `~/.profile` instead.

## Bot commands

| Command | Reply |
| --- | --- |
| `/status` | Status of the Pi and guard mode, with a fresh photo, day or night, in about 2 seconds |
| `/guard` | Start guard mode: watch for motion and send photo bursts. While guarding, it takes a new reference picture for the tamper alert |
| `/rest` | Stop guard mode and turn the camera off |
| `/ignore` | On its own: a photo with the numbered motion grid and the ignored cells. With cells, set them: `/ignore 4,8,10-12`, `/ignore none` |
| `/rename` | Show the name, or change it: `/rename Front Door` |
| `/start`, `/help` | The list of commands |
| Anything else | "Unknown command" and the list |

Messages from anyone else, or from you in a group, get no reply. When a stranger messages the bot, you get a Telegram alert with their user ID, @username and name (never their message). It's sent at most once per stranger per hour, then with the number of attempts since the last alert.

## The watchdog's name

The watchdog has a name, `Watchdog` by default, used in its messages ("Hello, Front Door is back online", "Someone else tried to use Front Door", "Front Door: motion detected") and as the bot's display name in Telegram.

- `/rename Front Door` changes it: it's saved as `WATCHDOG_NAME` in the settings file and used straight away. `/rename` on its own shows the current name.
- Names are 1 to 32 characters on one line. Telegram limits how often a bot's display name can change; if it refuses, the new name still applies to the messages and you're told.
- You can also set `WATCHDOG_NAME` in the settings file by hand and restart the service.

## Guard mode

`/guard` keeps the camera running and checks for motion twice a second. `/rest` stops it and turns the camera off.

- **Start delay:** detection starts 10 seconds after `/guard`, so you can step out of view.
- **Motion:** 3 photos 1 second apart arrive as one Telegram album, captioned `Motion detected, <date and time>`. Then it stays quiet until there's been no motion for 1 minute, and the next motion sends a new burst.
- **Light changes** (a lamp switched on, the sun through a window) change the whole picture at once. They aren't counted as motion: detection pauses for 3 seconds and carries on.
- **`/status` works while guarding.** It uses the running camera.
- **Guard mode survives restarts.** After a reboot, power cut or deploy it comes back in the same mode, with detection starting after the 10-second delay. If the saved mode can't be read, it starts resting and tells you.
- **Camera errors:** if the camera fails while guarding, you get `Guard camera error. Retrying every 30 seconds.` and then `Guard camera working again.` once it's back. Until then `/status` shows `Guard: on, camera not working`, and the eyes search under the big `?` as if the view were blocked.
- **Camera freezes:** a frozen camera restarts the bot. After 3 freezes within 15 minutes, guard mode pauses and you're told to send `/guard` to try again.

### Tamper alert

Guard mode also notices when the camera view is blocked: a hand or cloth over the lens, a torch held at it, or the camera turned to a wall or a different view. Someone or something right in front of the camera counts too, if it hides most of the view (80% by default). Someone standing a few metres away doesn't: they set off the normal motion burst instead.

- **Alert:** after `WATCHDOG_TAMPER_SECONDS` (default 10) without a view, you get one photo captioned `Front Door: camera view blocked, something is covering or blinding the camera`, with the date and time. No repeats while it stays blocked.
- **Clear:** after 5 seconds of a normal view again, you get one photo captioned `camera view clear again`. Whoever blocked it may still be in that photo.
- **How it knows:** when detection starts, it keeps a tiny reference picture in memory (never on the SD card) and compares every check with it, in 48 tiles of about 2% of the picture each. A tile counts as blocked when its outlines no longer match, or when detail appears on a bare wall or disappears from a detailed area. When at least `WATCHDOG_TAMPER_BLOCKED_PERCENT` (default 80%) of the tiles look blocked, the camera view counts as blocked. Tiles that are bare wall in both pictures, and tiles in ignored cells, are left out of the count. A flat picture (a covered lens) always counts as blocked, even straight after a restart. Night is fine if IR lights keep the view visible. Un-ignoring a cell takes a new reference picture. Slow changes, like a moved chair or sunlight moving across the view, update the picture once a minute while nothing moves. The picture from when guarding started is also kept, so blocking the view bit by bit still alerts once most of it differs from the start. A smeared lens counts as blocked too. After a big change to the view on purpose, send `/guard` while guarding to take new pictures.
- **Moved the camera on purpose?** Send `/guard` while guarding: it takes a new reference picture 10 seconds later, once you've stepped away. The picture is only taken when nothing has moved for a few seconds.
- **No internet:** if the camera is still blocked when the internet comes back, the alert is sent then, with a fresh photo. If it can see again by then, the back-online message says how many times the camera was blocked.
- **Eyes:** while the camera is blocked, the stern eyes glance quickly all around under a big `?`.

| Setting | Default | What it does |
| --- | --- | --- |
| `WATCHDOG_TAMPER_BLOCKED_PERCENT` | `80` | How much of the watched picture must look blocked (20 to 100) |
| `WATCHDOG_TAMPER_SECONDS` | `10` | How long it must stay blocked before the alert (10 to 600) |

Restart the service after changing them. To see the measured share at every check, set `WATCHDOG_LOG_LEVEL=DEBUG` and watch for `Tamper check:` lines in the logs.

### Alert buttons

Motion alerts are followed by a short message, `Motion in cell 7.`, with four buttons. A Telegram album can't carry buttons itself. "Camera view blocked" alerts carry the first three on the photo.

| Button | What it does |
| --- | --- |
| Rest | Same as `/rest`: stop guarding, camera off |
| Status | Same as `/status`: the Pi's status with a fresh photo |
| Snooze 15 min | Guard keeps running, but motion and "camera view blocked" alerts aren't sent for `WATCHDOG_SNOOZE_MINUTES` (default 15, 1 to 1440; the button shows the length). Then one message says what was held back. Pressing it again restarts the snooze and keeps what was already held back. If the camera is still blocked when the snooze ends, the message says so. `/rest` ends a snooze quietly, and so does a restart. Pi health alerts are never snoozed. |
| Ignore cell N | Adds the cell with the most motion to the ignore list, like `/ignore` |

Restart the service after changing `WATCHDOG_SNOOZE_MINUTES`. Buttons on older alerts keep working. Only you can use them, in your private chat with the bot.

### Ignoring parts of the picture

The picture is split into 4 columns x 3 rows = 12 numbered cells, left to right, top to bottom.

1. Send `/ignore` on its own to get a photo with the numbers on it, and the ignored cells shaded.
2. Send `/ignore` with the cells to skip, for example `/ignore 4,8,10-12`. It applies straight away, even while guarding.
3. `/ignore none` clears the list.

The list lives in the settings file as `WATCHDOG_GUARD_IGNORE_CELLS`. `/ignore` edits only that line. You can also edit it by hand; the bot re-reads it on every `/guard` and `/ignore`. A bad value keeps the last good list and you're warned.

### Guard settings

In `~/.config/mamaev-watchdog/watchdog.env` on the Pi (restart the service after changing the first two):

| Setting | Default | What it does |
| --- | --- | --- |
| `WATCHDOG_GUARD_CHECK_SECONDS` | `0.5` | Seconds between motion checks (0.2 to 60) |
| `WATCHDOG_GUARD_SENSITIVITY` | `medium` | `low`, `medium` or `high`: how much of the picture must change (about 3%, 1% or 0.5%) |
| `WATCHDOG_GUARD_IGNORE_CELLS` | empty | Cells to ignore, like `4,8,10-12` |

### Back-online messages

- When the Pi itself restarts (a reboot or a power cut), the watchdog messages you: "Hello, Front Door restarted and is back online. Guard mode is on." A restart of just the bot on the same boot (a deploy, a quick crash recovery) stays quiet, unless something needs your attention: the camera froze, the saved mode couldn't be read, or a setting is wrong. The watchdog doesn't store when it went offline (that would mean writing to the SD card all the time), so the messages don't say how long it was off.
- When the internet comes back after 1 minute or more while the Pi kept running, you get "Back online after N minutes without internet", with how many motion events were missed. Missed motion is always reported, even after a short outage.
- The Pi can't tell you it's going offline, because it has no connection at that moment.

## Pi health

The watchdog checks the Pi itself every `WATCHDOG_HEALTH_CHECK_MINUTES` (default 60) and messages you only when a problem appears or clears. A healthy Pi stays silent: send `/status` for the full picture.

| Problem | Alert when | OK again when |
| --- | --- | --- |
| Power | The power supply is too weak right now (under-voltage) | It isn't at a later check |
| Heat | 75°C or more, or the Pi is slowing itself down because of heat | Below 70°C and no longer slowing itself down |
| Disk | Less than 1 GB free | 1.5 GB or more free |
| SD card | The SD card has switched to read-only (often a failing card) | It's writable again |

- **Short power dips:** the Pi remembers whether the power dipped at any time since it started. A dip that came and went between two checks is reported once ("dipped since the last check"). After a real reboot, the first check also reports a dip from before the bot started. After that first dip, later short dips can't be seen until the next reboot, so a shorter interval catches more.
- **Weak power supply?** Use the official supply for your Pi (5.1 V, 2.5 A for a Pi 3) and a short, thick cable. Under-voltage slows the Pi down and can crash it or damage the SD card.
- **Delays:** with the default interval, an alert can come up to an hour late. Alerts that can't be sent wait for the internet.
- **Restarts:** after a deploy or a crash, problems that are still there are announced again, once each.
- Nothing is written to the SD card: the checks only read what the Pi reports (`vcgencmd get_throttled`, `/sys` and `/proc`).

| Setting | Default | What it does |
| --- | --- | --- |
| `WATCHDOG_HEALTH_CHECK_MINUTES` | `60` | Minutes between health checks (1 to 1440). Restart the service after changing it. |

## Eyes on the screen

With a screen, the Pi shows a pair of animated ASCII eyes from boot. They're a fun face for the device and show that the watchdog is alive.

| What happens | The eyes |
| --- | --- |
| Nothing for a while | Glance around and blink now and then |
| No command for 10 minutes | Close slowly and sleep, with `z z Z` floating up |
| `/status`, or `/ignore` on its own | Wide stare, a `*` flash, then a blink |
| `/ignore` with cells, or an Ignore cell button | A blink |
| `/start`, `/help` | Look up as if thinking, then happy `^ ^` eyes |
| Unknown command | Roll around with a `?` above |
| A stranger messages the bot | Wake up and squint suspiciously, in yellow |
| Bot down, or no internet while resting | Red `X X` until the bot is back |
| Guarding | Stern eyes with a heavy brow, scanning slowly left and right. They never fall asleep. |
| Motion while guarding | The eyes snap to where it moved, flash for the photos, and keep watching that spot while it moves |
| No internet while guarding | Stern eyes keep watching, with a big red `!` above them: alerts can't reach you |
| Camera blocked or failing while guarding | Stern eyes glance quickly all around, with a big `?` above them (the red `!` wins if the internet is down too) |

- **Esc twice** (within a second) exits to a normal `bash` prompt for troubleshooting. Type `exit` (or press Ctrl+D) to bring the eyes back.
- **Settings** in `~/.config/mamaev-watchdog/watchdog.env` on the Pi:
  - `WATCHDOG_EYES_SLEEP_MINUTES`: minutes without a command before the eyes sleep. Default `10`.
  - `WATCHDOG_EYES_COLOUR`: the normal colour. One of `light-blue` (default), `blue`, `light-cyan`, `cyan`, `light-green`, `green`, `white`, `light-magenta`, `magenta`. Red and yellow are kept for warnings.
  - `WATCHDOG_EYES_PUPIL_DARK_LUX` and `WATCHDOG_EYES_PUPIL_BRIGHT_LUX`: the pupils and iris react to light, full size at or below the dark level and smallest at or above the bright level. Defaults `100` and `300`. The camera tool suggests them for your camera view. For example, on the reference build a dark room with the IR LEDs is about 63 lux, and a lamp about 275.
  - `WATCHDOG_EYES_PUPIL_BRIGHT_SIZE` and `WATCHDOG_EYES_IRIS_BRIGHT_SIZE`: how small they get in bright light, as a share of full size. Defaults `0.4` and `0.7`. The pupil never shrinks below one character.

  In guard mode the light is measured live and the eyes react within a second or two. While resting the camera is off, so the size changes only when a photo is taken (`/status`, or `/ignore` on its own) and stays until the next reading. The bot and the eyes both log `Light level ... lux` when the light changes, to help pick values.

  Changes apply the next time the eyes start: Esc twice, then `exit`, or a deploy. A bad value falls back to the default and is logged.
- **How they start:** `scripts/deploy.sh` adds a marked block to `~/.profile` that runs the eyes on `tty1` only (SSH is unaffected) and restarts them if they crash. Each deploy restarts them with the new code. With `WATCHDOG_SCREEN=no`, deploy removes the block instead.
- **Log:** in the system journal, kept in RAM like the bot's: `journalctl -t mamaev-eyes`. `WATCHDOG_LOG_LEVEL` applies to the eyes too.
- **Try them on your computer:** `.venv/bin/python -m mamaev_watchdog.eyes` in an 80x24 terminal (see "Development" for the setup). With no bot running, they turn red after 15 seconds.

## Settings on the Pi

All bot settings live in `~/.config/mamaev-watchdog/watchdog.env` on the Pi (mode 600). `deploy/watchdog.env.example` lists every setting with a comment. To change one, edit the file on the Pi, then restart the service. The camera tool and `/ignore` and `/rename` edit their own lines for you.

| Setting | Default | What it does |
| --- | --- | --- |
| `WATCHDOG_BOT_TOKEN` | (none) | The bot token from @BotFather. Required. Keep it secret. |
| `WATCHDOG_ALLOWED_USER_ID` | (none) | Your numeric Telegram user ID. Required. Only this user can use the bot. |
| `WATCHDOG_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `WATCHDOG_NAME` | `Watchdog` | See "The watchdog's name" |

The other settings are described with their features: camera and night mode in "Camera setup", guard mode in "Guard settings", the tamper alert in "Tamper alert", the snooze in "Alert buttons", health checks in "Pi health" and the eyes in "Eyes on the screen".

## SD card wear

SD cards wear out with writes, so the watchdog keeps them rare:

- **Logs** from the bot and the eyes go to the system journal, which the reference build's Raspberry Pi OS keeps in RAM (`Storage=volatile`). They're lost on reboot.
- **The state file** (`~/.local/state/mamaev-watchdog/state.json`) is written only when guard mode changes, a camera freezes, or the Pi has booted again. Nothing is written on a schedule.
- **Photos** stay in memory and are never saved.
- **Swap** is in RAM (`zram`), and `/tmp` is in RAM too, on the reference build.
- `setup-pi.sh` turns off the daily manual-page index and makes the package checks weekly.

## Operate

On the Pi (`ssh watchdog.lan`, or your `WATCHDOG_HOST`):

```sh
systemctl --user status mamaev-watchdog      # is it running?
journalctl --user-unit mamaev-watchdog -f      # live logs
systemctl --user restart mamaev-watchdog     # restart
systemctl --user stop mamaev-watchdog        # stop (frees the camera)
```

To change the code: edit it on your computer, run the tests, then `scripts/deploy.sh`.

To change a setting: edit `~/.config/mamaev-watchdog/watchdog.env` on the Pi, then restart the service.

To change the screen or the Pi address: run `scripts/setup.sh` again.

## Development

On your computer, with Python 3.11 or newer:

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Tests use a fake camera, so they run without a Pi. `picamera2` exists only on the Pi and is imported only inside methods of `camera.py`, `measure.py` and `camera_setup.py`. GitHub Actions runs the tests and lint on every push and pull request, on Python 3.11 and 3.13.

| Path | What it is |
| --- | --- |
| `src/mamaev_watchdog/config.py` | Settings from environment variables |
| `src/mamaev_watchdog/light.py` | Day or night choice from camera metadata |
| `src/mamaev_watchdog/photo.py` | Photo type, camera interfaces and the camera hang timeout |
| `src/mamaev_watchdog/camera.py` | Pi camera capture |
| `src/mamaev_watchdog/bot.py` | Telegram commands and owner-only check |
| `src/mamaev_watchdog/runtime.py` | The bot's shared state (`BotState`) and the factory that makes it |
| `src/mamaev_watchdog/snooze.py` | Snooze: alerts held back for a while, then a summary |
| `src/mamaev_watchdog/__main__.py` | Entry point |
| `src/mamaev_watchdog/measure.py` | Light reading helper for calibrating by hand |
| `src/mamaev_watchdog/camera_setup.py` | The camera tool: tuning file, night exposure and light levels |
| `src/mamaev_watchdog/credentials.py` | Writes the bot token and user ID sent by setup into the settings file |
| `src/mamaev_watchdog/link.py` | Messages from the bot to the eyes (local socket) |
| `src/mamaev_watchdog/alerts.py` | Stranger alerts and their rate limit |
| `src/mamaev_watchdog/health.py` | Telegram reachability and the heartbeat to the eyes |
| `src/mamaev_watchdog/notices.py` | Messages waiting for Telegram, sent once it's reachable |
| `src/mamaev_watchdog/pi_health.py`, `status.py` | Pi health readings and alerts, and the `/status` caption |
| `src/mamaev_watchdog/eyes/` | The eyes: shapes, drawing, animation, settings and the curses app |
| `src/mamaev_watchdog/guard.py` | Guard mode: burst and quiet-period logic and the motion loop |
| `src/mamaev_watchdog/motion.py` | Motion detection between frames, with the ignore grid |
| `src/mamaev_watchdog/tamper.py` | Tamper check: whether the camera view is blocked |
| `src/mamaev_watchdog/cells.py`, `grid.py` | Ignore-cell lists and the grid photo `/ignore` sends |
| `src/mamaev_watchdog/state.py`, `online.py` | Saved guard mode and the back-online messages |
| `src/mamaev_watchdog/names.py` | The watchdog's name in its messages (`/rename`) |
| `src/mamaev_watchdog/settings_file.py` | Reading and safely editing the settings file |
| `deploy/` | systemd user service, settings example and the `.profile` block for the eyes |
| `scripts/setup.sh` | Interactive setup, run on your computer |
| `scripts/setup-pi.sh` | System setup on the Pi (run with `sudo`) |
| `scripts/deploy.sh` | Copy, install and restart on the Pi |
| `scripts/lib/common.sh` | Shared shell helpers: reading and writing `watchdog.local.env`, the eyes fit check |
| `watchdog.local.env.example` | The keys of your setup answers file |
| `.github/workflows/test.yml` | Tests and lint on GitHub Actions |
| `docs/design/` | Designs and implementation plans |

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Setup says `Can't connect to watchdog.lan over SSH with a key` | Follow "SSH key" in the Quick start, and connect once by hand with `ssh watchdog.lan` to accept the host key and load your passphrase. Check the address setup asked for. |
| "the power supply is too weak" alerts | Use the official power supply for your Pi and a short, thick cable. Check `/status` afterwards. |
| "camera view blocked" after you moved the camera on purpose | Send `/guard` while guarding and step away: it takes a new reference picture 10 seconds later. |
| `ssh: connect to host ... port 22: Connection refused` | Imager's settings weren't applied, so SSH is off and there's no user. Rewrite the card and click **Yes** to apply the settings. |
| `Permission denied (publickey)` | SSH isn't offering the right key. Check the `~/.ssh/config` block, or run `ssh -i ~/.ssh/watchdog_ed25519 <your-pi-user>@watchdog.lan`. |
| Screen upside down or tiny text | Run `scripts/setup.sh` again with the right rotation and font size, then reboot. It replaces the old setting. |
| Setup says the eyes don't fit | Choose a smaller font size, such as 8x16, or another resolution. |
| Camera not found | Power off, reseat the ribbon cable (contacts facing the HDMI port on a Pi 3), then `rpicam-hello --list-cameras`. |
| Telegram says "Photo failed: camera error." or "Guard camera error" | Another program is using the camera, or the camera failed. Check `journalctl --user-unit mamaev-watchdog -n 50`. |
| Bot doesn't reply | Wrong token or user ID in the settings file, or the service is down. Check `systemctl --user status mamaev-watchdog` and the logs. |
| Day photos look pink | Normal for a NoIR camera. The NoIR tuning file (such as `ov5647_noir.json`) reduces it. |
| Night photos are black | With IR LEDs: they aren't lighting. In the dark they glow faintly red. Check their screws, which also carry power. Without IR lights: set `WATCHDOG_NIGHT_LONG_EXPOSURE=yes`, or run the camera tool. |
| No eyes on the screen | Check `WATCHDOG_SCREEN=yes` in `watchdog.local.env`, `~/.profile` has the `mamaev-watchdog eyes` block (run deploy), the screen is logged in automatically (run setup again), and `journalctl -t mamaev-eyes`. |
| The screen shows a `bash` prompt | Someone pressed Esc twice. Type `exit` to bring the eyes back. |
| Red `X X` eyes | The bot service is down or there's no internet. Check `systemctl --user status mamaev-watchdog` and the logs. |
| Motion photos for no reason | Set `WATCHDOG_GUARD_SENSITIVITY=low`, or send `/ignore` for the grid photo, then `/ignore` the cells with the TV, window or curtain. |
| No motion photos | Check you sent `/guard` (the eyes look stern), wait 10 seconds after it, and check the logs. Ignored cells aren't watched. |
| Covering the camera doesn't alert | The alert needs at least `WATCHDOG_TAMPER_BLOCKED_PERCENT` (default 80%) of the picture blocked for `WATCHDOG_TAMPER_SECONDS` (default 10), counted after the 10-second start delay. A snooze holds the alert back until it ends. |
| `Config error: ...` in the logs and the service shows `failed` | A setting is missing or wrong (the message names it), or Telegram rejected the token. The service stops instead of restarting in a loop. Fix `~/.config/mamaev-watchdog/watchdog.env`, then run `systemctl --user restart mamaev-watchdog`. |

## Licence

MIT. See [LICENSE](LICENSE).

Written by Kirill Mamaev (kirill@mamaev.net, GitHub [kirillmamaev](https://github.com/kirillmamaev)).
