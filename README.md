# Sonos PC Sync

**Use Sonos as your PC speakers without the lip-sync lag.** Free, for Windows + Chrome.

![The problem: with Sonos as PC speakers the sound arrives about 2 seconds after the picture. The fix: a Chrome extension holds the picture back 2 seconds so both arrive together, with no Sonos Port or Amp needed](docs/at-a-glance.svg)

Sonos buffers any sound streamed to it for about 2 seconds, so YouTube lips move before you hear the
words. Sonos has no setting to turn that off. The usual fix is a ~$600 Sonos Port or Amp with a cable.

This repo fixes it for free:

- **Bridge**: sends your PC's sound to a Sonos room.
- **Chrome extension**: holds the video picture back by the same delay, so they match.
- **Click test**: measures your exact delay. Fine-tune it 1 ms at a time.

## Set it up with an AI agent (easiest)

Open **Claude Code** or **Codex** on your PC and paste this:

```text
Set up Sonos PC Sync for me on this Windows PC: https://github.com/TrackerXXX23/sonos-pc-sync

1. Clone the repo to a permanent folder (for example C:\dev\sonos-pc-sync) and read the README.
2. Find a Python that can "import audioop": Python 3.12 or older, or 3.13+ with
   "pip install audioop-lts". If there's none, tell me and stop.
3. Run: python bridge\sonos_bridge.py --list
   Show me my Windows playback devices and Sonos rooms, and ask which room to use.
4. I need a spare playback device that nothing else uses, named "Sonos Desk".
   If one already exists, use it. If not, suggest one from the list (a virtual one, like
   Steam Streaming Speakers or VB-Audio Virtual Cable) and ask me to rename it to "Sonos Desk"
   in Windows Sound settings, or pass its exact name with -Device instead.
   Don't install anything without asking me first.
5. Run: powershell -ExecutionPolicy Bypass -File .\install.ps1 -Room "<my room>"
   (add -Device "<name>" if it isn't "Sonos Desk"). Confirm it says the bridge is running.
6. Walk me through loading the Chrome extension one step at a time:
   chrome://extensions > turn on Developer mode > Load unpacked > pick the "extension" folder > pin it.
7. Tell me to set my Windows sound output to Sonos Desk, open the extension and run the click test.
```

## Set it up yourself

**You need:** Windows 10/11, Python 3.12, Chrome, a Sonos on the same network, and a spare
playback device (a virtual one is best, like [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)
or Steam Streaming Speakers).

1. **Rename the spare device** to `Sonos Desk` in *Settings → System → Sound*.
2. **Find your room name:**
   ```powershell
   python bridge\sonos_bridge.py --list
   ```
3. **Install the bridge.** This starts it at sign-in and restarts it within a minute if it ever stops:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Room "Living Room"
   ```
4. **Load the extension:** `chrome://extensions` → **Developer mode** on → **Load unpacked** →
   pick the `extension` folder → pin **Sonos Sync**.
5. **Set the delay:** switch your Windows output to *Sonos Desk*, click the extension, and choose
   **Run the click test**. Tap Space on each click, then nudge until the flash lands on the click.

That's it. Pick *Sonos Desk* as your output and videos line up. Switch to headphones and everything
goes back to normal on its own.

## If the sound drops

Open **Sonos PC Sync** in the Windows notification area. It may be under the hidden icons arrow.
Click the icon for live diagnostics or right-click for quick actions.

- A blue play icon means the PC has sound and the speaker is receiving the stream.
  Blue dots can also mean a connected room is waiting for sound. Check **Audio detected**.
- An amber warning means the bridge needs attention. It retries a lost connection after
  1, 2, 4, 8, 16 and then 30 seconds between attempts. It checks the last working address,
  the configured host and available IPv4 adapters. It reopens a missing Windows device automatically.
- **Reconnect now** rebuilds the stream without changing volume or switching the Windows output.
  If another source took over or Sonos was explicitly paused, automatic playback steps aside.
  A manual reconnect can replace that source. A stopped PC stream with ongoing audio is treated as a drop.
- **Restart bridge** uses the installed scheduled task to restart just the PC bridge. The tray
  stays available if the audio process exits. The scheduled task checks both at sign-in and every minute.
- **Open log** shows recent connection events. Diagnostics and errors stay local in
  `%TEMP%\SonosBridge.status.json` and `%TEMP%\SonosBridge.log`. The Chrome status endpoint
  remains read-only and returns only the selected and streaming flags.

To run offline checks on Windows, use `python -m unittest discover -s tests` and
`powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\bridge\tray.ps1 -SelfTest`.
These use mock playback and a local test socket. They do not control a Sonos room.

## How it works

![How Sonos PC Sync works: sound goes through the bridge to the Sonos, which adds about 2 seconds; the Chrome extension holds the video picture back by the same delay so both arrive together](docs/how-it-works.svg)

- **Bridge:** records the *Sonos Desk* device and streams it to your Sonos room over Wi-Fi.
- **Extension:** copies each video frame and shows it again after your delay, right over the video.
  Site controls keep working.
- **Status check:** the bridge tells the extension (on `127.0.0.1` only) whether your sound is on the
  Sonos, so the delay only turns on when it's needed.

## Good to know

- **Works on:** web video in Chrome (YouTube and most sites).
- **Doesn't work on:**
  - desktop apps like VLC or games;
  - Netflix, Disney+ or Prime, which block copying frames, so they play normally.
- **Memory:** uses up to about 640 MB while a 1080p video is playing.
- **Uninstall:** run `.\install.ps1 -Uninstall`, then remove the extension in Chrome.
- **Bridge options:** `--room`, `--device`, `--host IP` (if your Sonos isn't found), `--list`.
  Settings are saved in `bridge/config.json`. Log: `%TEMP%\SonosBridge.log`.
- **Privacy:** everything stays on your PC and home network.

<sub>Sonos delay on PC · Sonos lag on Windows · Sonos lip sync on YouTube · Sonos One as computer speakers · Sonos audio out of sync with video</sub>
