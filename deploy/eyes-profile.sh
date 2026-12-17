# >>> mamaev-watchdog eyes >>>
# Show the watchdog eyes on the Pi's own screen. Esc twice exits to bash,
# and "exit" at that prompt brings the eyes back. Managed by scripts/deploy.sh.
if [ "$(tty)" = /dev/tty1 ]; then
  while true; do
    "$HOME/mamaev-watchdog/.venv/bin/python" -m mamaev_watchdog.eyes && break
    sleep 2
  done
fi
# <<< mamaev-watchdog eyes <<<
