# Server Chrome

- Image: `lscr.io/linuxserver/chrome:latest` (LinuxServer Selkies)
- URL: https://chrome.speedtest.xuchengcat.cn:444
- Start/update: `docker compose pull && docker compose up -d` from this directory.
- Fixed desktop: 2560 × 1440. Automatic client resize disabled.
- Browser settings, extensions and sessions: `./config` (private, Git ignored).
- Host media `/mnt/HDD14T/Media_Data_HDD` mounted read/write at `/media`.
- Downloads prompt for location; choose `/media` and the desired subfolder.
- Cat Catch official Chrome Web Store ID: `jfedfbgedapdagkghmgibemcoggfppbb`.
- Managed policy auto-installs/updates Cat Catch and pins its toolbar icon.
- Policy file: `policies/managed/chrome.json`, mounted read-only.
- Browser policy checks: `chrome://policy`; installed extensions: `chrome://extensions`.
- Access via shared Nginx Proxy Manager and existing TLS certificate; no host ports published.
- Does not mount Docker socket or host root. Media permissions are not modified.

Open the URL in a local browser, then use the Chrome address bar inside the remote desktop to browse. Click the Cat Catch toolbar icon to open the extension. Browser data is private and must never be committed to Git.

Network access uses the existing host proxy through the private `chrome-proxy` relay. Its upstream credential is stored only in `private/upstream` (mode 600, Git ignored); the relay runs as UID 1000 without capabilities and exposes no host ports. Browser policy routes public traffic through this relay and bypasses local addresses. No user account is logged in automatically.

## Cat Catch external downloader (2026-11-20)

Installed N_m3u8DL-RE 0.6.0-beta (official linux-x64 release), FFmpeg/FFprobe
7.1.5, and the shared libraries needed by FFmpeg under `/config/tools/m3u8dl`.
This directory, the desktop protocol registration and Cat Catch settings are all
inside the existing persistent `/config` mount; no container restart was needed.

Cat Catch `m3u8dl` mode is RE (2). Its template passes the URL, title, Referer and
Cookie when available. `/config/tools/m3u8dl/launch.py` handles `m3u8dl:` and
`m3u8dlre:` without a shell and opens a terminal showing download progress.
It fixes the output directory to `/media/m3u8dl`, uses four download threads and
eight retries, routes public requests through `http://chrome-proxy:8080`, and
uses the persisted native FFmpeg for MP4 muxing. Loopback test URLs bypass the
proxy. Closing the download terminal interrupts its task.

Usage: in Cat Catch M3U8 parser, choose `调用m3u8DL`, then `调用`; allow opening
`猫抓 m3u8DL 下载器` in Chrome's prompt. Files are on the host at
`/mnt/HDD14T/Media_Data_HDD/m3u8dl`. Online FFmpeg/MP4 checkbox settings do not
control the external downloader. Source authentication/403 restrictions still
apply; browser cookies alone may not satisfy every source.

Validation: generated a local 3-second HLS sample, invoked the registered scheme
with xdg-open and then from the actual Cat Catch button, verified both native
runs exited 0 and produced MP4; FFprobe verified duration 3.000 seconds. This
was a wiring/merge test, not a full >2GB download or validation of the previously
failing remote source. Test server and generated downloads were removed.

The protocol handler also accepts `--check-segments-count false` as an explicit
per-task option. Count checking remains enabled by default. This option permits
merging available segments despite a count mismatch; it cannot reconstruct
missing content or fix corrupt/decryption-failed segments. For this mode the
handler omits `--del-after-done` so source segments remain available for recovery.

Recovery completed: existing 2899/2905 TS segments were merged locally to
`/media/m3u8dl/SSPD-143_local-merged_missing-6-segments.mp4` (4,904,492,301 bytes,
03:13:13.630). Six missing segments account for 24 seconds. Original segment
files remain intact. FFmpeg concat used explicit original EXTINF durations to
avoid accumulating per-segment timestamp padding. FFprobe confirmed H.264
1920x1080 and AAC tracks; decoding checks at the start, across the first missing
interval and near the end passed. No full-length decode validation was done.
Report: `/config/tools/m3u8dl/recovery-20261120/report.json`.
The user's force-merge argument was initially in the disabled invokeText field;
it has now also been saved in the active m3u8dlArg field and checked after reload.
