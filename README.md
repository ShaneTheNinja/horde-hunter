# Horde Hunter

Keeps retrying Horde character creation on the **WoW Forever PvP ruleset** until the faction lock ("This faction is currently unavailable on this ruleset due to population imbalance") lets one through. When it gets through, it sends an alert to your phone.

> **Unofficial, use at your own risk.** This project is not affiliated with or endorsed by Blizzard Entertainment. Blizzard's terms of use prohibit automating the game. The tool only reads the screen and clicks through the character-creation menus. It never touches game files or memory, and it stores no password. Even so, you are responsible for how you use it.

## How it works
1. Launches WoW Forever through the Battle.net app (`Battle.net.exe --exec="launch WoWF"`). Battle.net handles the login.
2. Switches to the PvP ruleset, picks the first Horde race, rolls a random name and clicks **Finish**.
3. Reads the result with the OCR built into Windows:
   - **Faction unavailable:** clicks Okay and tries again in 45–75 s.
   - **Throttled:** backs off for 5–10 minutes. Clicking nonstop gets you throttled.
   - **Name rejected:** rolls a new name.
   - **Back at character select after Finish:** success. It sounds an alarm, saves a screenshot, sends a phone alert, shows a popup and stops. The game stays open.
4. Every 15 minutes it fully closes and relaunches the game for a fresh session. It also relaunches whenever it gets stuck or disconnected, and it waits through login queues.

It accepts any Horde character. Once you have one on the ruleset, you can delete it and make the character you actually want.

## Requirements
- Windows 10 or 11
- [Python](https://www.python.org/downloads/) 3.10 or newer. Tick **Add python.exe to PATH** in the installer.
- WoW Forever installed through the Battle.net app, with Battle.net set to sign you in automatically ("Keep me logged in").
- The English game client. The script finds buttons by their English labels ("Finish", "Okay", ...) using the English OCR language that comes with English Windows.
- No character on the PvP ruleset yet. If you already have one there, the script stops and says so. An Alliance character there blocks Horde for good.

## Setup
1. Download the code: click the green **Code** button, then **Download ZIP**, and extract it to a folder such as `C:\HordeHunter`. If Windows warns about downloaded files, right-click the ZIP, choose **Properties**, tick **Unblock**, then extract it again.
2. Double-click **`Setup.cmd`**. It creates a Python environment in `.venv`, installs the packages from `requirements.txt`, and creates `config.json` with your own private phone-alert topics.
3. Optional: set up [phone alerts](#phone-alerts-optional).

## Run it
- **Now:** double-click `Start-HordeHunter.cmd`. To stop at a set time, run `Start-HordeHunter.cmd --until 09:00` instead.
- **Every night:** run `powershell -ExecutionPolicy Bypass -File .\Install-NightlyTask.ps1`. It runs from 11 PM to 9 AM by default; change that with `-Start 22:00 -Until 10:00`. Remove the task with `-Remove`.
- **Stop:** press `Ctrl+Shift+Q`, push the mouse into the top-left corner of the screen, or close the console window.

The script moves your real mouse, so leave the PC alone while it runs. While the hunt runs, it keeps the PC awake and the screen on. It can't do anything on the lock screen, though, so stay signed in and don't press Win+L. Turn off any other auto clicker first.

### Command-line options
| option | what it does |
|---|---|
| `--until HH:MM` | stop at this local time |
| `--interval MIN MAX` | seconds to wait between attempts |
| `--restart-minutes N` | relaunch the game every N minutes |
| `--detect` | print what the script currently sees on screen, then exit (for troubleshooting) |
| `--test-alert` | send a test phone alert, then exit |
| `--setup` | create `config.json` with private alert topics, then exit (`Setup.cmd` runs this) |

## Phone alerts (optional)
Alerts go through the free [ntfy](https://ntfy.sh) app. You don't need an account.
1. Install **ntfy** on your phone from the Play Store or App Store.
2. Tap **+** and subscribe to the topic that `Setup.cmd` printed, or scan `phone-alerts-qr.png`. The topic is also saved as `notify.ntfy_topic` in `config.json`.
3. Double-click `Test-PhoneAlert.cmd` to check that alerts arrive.

You get:
- an **urgent** alert when a Horde character is created
- a normal alert if the PC is locked and the hunt can't run
- a quiet alert when a timed run ends

**Log on your phone:** to follow along, subscribe to the second topic, `notify.ntfy_log_topic` (QR code: `phone-log-qr.png`). Every 10 minutes it gets a short summary of attempts plus anything unusual, sent silently. It's batched so a whole night stays well under ntfy's free limit of about 250 messages a day.

Anyone who knows a topic name can read its messages. Keep your topics private; `.gitignore` keeps `config.json` and the QR codes out of git. Alerts never contain account details.

To get pinged on **Discord** instead (or as well), paste a channel webhook URL into `notify.discord_webhook`.

## Settings (`config.json`)
| key | meaning |
|---|---|
| `battlenet_path` | where `Battle.net.exe` is installed |
| `launch_code` | Battle.net launch code for WoW Forever (`WoWF`) |
| `wow_exe_suffix` | identifies the WoW Forever `Wow.exe` among other WoW versions |
| `ruleset` | ruleset to hunt on, as labeled in the game: `PvP`, `Normal`, `Roleplay`, `Roleplay PvP` |
| `attempt_interval_seconds` | random wait between Finish clicks |
| `throttle_backoff_seconds` | wait after a "throttled" message |
| `restart_every_minutes` | how often to fully relaunch the game |
| `stuck_timeout_seconds` | relaunch if the screen isn't recognized for this long |
| `launch_timeout_seconds` | how long to wait for the game window after launching |
| `alarm_seconds` | how long the success alarm plays |
| `notify.ntfy_topic` | ntfy topic for alerts |
| `notify.ntfy_log_topic` | ntfy topic for the log digest (leave empty to turn it off) |
| `notify.log_digest_minutes` | how often the log digest is sent |
| `notify.ntfy_server` | optional: your own ntfy server instead of `https://ntfy.sh` |
| `notify.discord_webhook` | optional: Discord webhook URL for alerts |

## Logs and troubleshooting
- **Live view:** `powershell -ExecutionPolicy Bypass -File .\Watch-Log.ps1` follows the log in color. Closing it doesn't stop the hunt.
- `logs\hunter_YYYY-MM-DD.log`: everything the script did.
- `logs\attempts.csv`: every attempt with its time and result. Handy for seeing when the lock opens.
- `screenshots\`: the success screenshot, plus any screen the script didn't recognize.
- `Start-HordeHunter.cmd --detect` prints the screen state and every piece of text the script can read. If a button isn't being clicked, start here.

## Tips
- Late night seems to work best. One successful run got through at about 3:20 AM local time, after 162 attempts.
- Click positions are fractions of the window size, tuned at 2560×1440. Other 16:9 sizes should work. Ultrawide or 4:3 windows may need the offsets in `horde_hunter.py` adjusted.
- If Blizzard changes the character-creation screens, the text checks in `classify()` may need updating.

## License
[MIT](LICENSE)
