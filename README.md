# Sonos PC Sync

**Fix the audio delay / lip-sync lag when you use Sonos speakers as PC speakers on Windows.**

![The problem: with Sonos as PC speakers the sound arrives about 2 seconds after the picture. The fix: a Chrome extension holds the picture back 2 seconds so both arrive together, with no Sonos Port or Amp needed](docs/at-a-glance.svg)

If you stream your Windows PC's sound to Sonos (AirPlay apps, Sonos "line-in" tricks, network streams),
you've probably noticed the sound arrives **1–3 seconds after the picture**. YouTube lips don't match,
and there's no setting in Sonos or Windows that fixes it.

This project fixes it for web video without buying any extra hardware (no Sonos Port, no Amp):

- **A small Windows bridge** (`bridge/`) sends whatever plays on one Windows playback device straight to a
  Sonos room over your network, with almost no added delay on the PC side.
- **A Chrome extension** (`extension/`) holds the *video picture* back by the Sonos delay, on any site,
  so the picture and sound line up again. It turns itself on only while your sound is actually going
  to the Sonos, and off when you switch to headphones or monitor speakers.
- **A click test** in the extension measures your exact delay, and you can fine-tune it to the
  millisecond.

![How Sonos PC Sync works: sound goes through the bridge to the Sonos, which adds about 2 seconds; the Chrome extension holds the video picture back by the same delay so both arrive together](docs/how-it-works.svg)

## Why Sonos lags behind your PC

Sonos speakers buffer every network stream for a couple of seconds before playing it, so drop-outs on
Wi-Fi don't cut the music. That buffer can't be turned off, and it's the same for AirPlay. The only
low-latency way into Sonos is a wired line-in (Sonos Port, Amp, Five, Era with the line-in adapter).
Speakers like the Sonos One have no line-in.

You can't make the sound arrive sooner, so this project makes the picture arrive later instead.

## What you need

- Windows 10 or 11
- Python 3.12 (the bridge uses `audioop`, which was removed in Python 3.13; on 3.13+ run
  `pip install audioop-lts`)
- Google Chrome (or another Chromium browser that can load unpacked extensions)
- Any Sonos room on the same network as the PC
- A spare playback device in Windows that nothing else uses. A virtual one is ideal, for example
  [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) or "Steam Streaming Speakers" if you have
  Steam installed.

## Setup

### 1. Name the playback device

In **Settings → System → Sound**, open your spare playback device's properties and rename it to
**Sonos Desk** (or any name; pass it with `--device`).

### 2. Install the bridge

First see your Sonos room names and Windows playback devices:

```powershell
python bridge\sonos_bridge.py --list
```

Then install it, using your room name:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Room "Living Room"
```

The installer saves your settings to `bridge/config.json` and sets up a scheduled task called
**Sonos PC Sync bridge**. That task starts the bridge when you sign in and checks it every minute.
If the bridge has crashed or been closed, the task starts it again, so it's always there when you pick
**Sonos Desk** as your output. If it's already running, the check exits instantly.

To remove it: `.\install.ps1 -Uninstall`

Now, whenever **Sonos Desk** is your Windows output and something plays, the bridge starts the Sonos
room and streams to it. Switch output back to your headphones and it stops.

You can also run it by hand without installing: `python bridge\sonos_bridge.py --room "Living Room"`.

Options:

| Option | What it does |
|---|---|
| `--room NAME` | Sonos room to play on (as named in the Sonos app) |
| `--device NAME` | Windows playback device to capture (default `Sonos Desk`) |
| `--host IP` | IP of any Sonos player, if discovery doesn't work on your network |
| `--select` | Make the device the Windows default output too |
| `--list` | List devices and rooms, then exit |

Options go on the command line or in `bridge/config.json` (see `config.example.json`).
The bridge logs to `%TEMP%\SonosBridge.log`.

### 3. Install the Chrome extension

1. Go to `chrome://extensions` and turn on **Developer mode** (top right).
2. Click **Load unpacked** and select the `extension` folder.
3. Pin **Sonos Sync** from the puzzle-piece menu.

### 4. Measure your delay

With sound going to the Sonos, click the **Sonos Sync** icon and choose **Run the click test**:

1. Tap **Space** each time you hear a click. This gives a rough delay.
2. Watch the flashing circle and nudge the delay until the flash lands exactly on the click.

Then play a YouTube video with someone talking and fine-tune from the popup with the
**▲/▼ 1, 10, 100 ms** buttons (or the arrow keys on the slider). Changes apply instantly.

## How it works

- The bridge captures the device with WASAPI loopback and serves it to the Sonos as a live 48 kHz WAV
  stream over HTTP. Sonos pulls it like an internet radio station.
- It also answers `http://127.0.0.1:47123/` with `{"selected": true|false, "streaming": true|false}`,
  so the extension knows whether your sound is on the Sonos right now. It only listens on localhost.
- The extension copies each video frame as it's shown, hides the original `<video>`, and draws the
  frames onto a canvas in the same spot, *delay* milliseconds later. Site controls stay on top and keep
  working. Pausing and seeking stay in step too, because the Sonos is still playing its buffered sound
  for the same amount of time.

## Limits

- **Web video in Chrome only.** Desktop apps (VLC, Spotify videos, games) aren't covered. VLC has its own
  audio-delay setting.
- **DRM video** (Netflix, Disney+, Prime Video) can't be copied by the browser, so those play normally
  without the delay.
- Sites that put the `<video>` element itself into fullscreen fall back to normal playback. YouTube's
  fullscreen works.
- Holding frames uses memory: up to about 640 MB per playing 1080p video at a 2-second delay.
- Not useful for games or calls. Nothing can make delayed sound feel instant.

## Privacy

Everything runs on your own PC and network. Nothing is sent anywhere else, and the extension only talks
to the bridge on `127.0.0.1`.

---

Keywords: Sonos delay PC, Sonos lag Windows, Sonos lip sync YouTube, Sonos One as computer speakers,
Sonos AirPlay delay Windows, Sonos audio out of sync with video, stream PC audio to Sonos.
