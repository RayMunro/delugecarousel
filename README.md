<p align="center">
  <img src="icon.png" width="128" alt="Deluge Carousel icon">
</p>

<h1 align="center">Deluge Carousel</h1>

Deluge Carousel watches Deluge and moves slow or stalled downloads to the back of
the queue, so Deluge starts the next torrents in line and your connection is not
left waiting on ones that are not moving. It never removes anything and never
touches torrents you paused yourself.

![The Deluge Carousel web interface](docs/screenshot.jpg)

## Contents

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Install on Unraid](#install-on-unraid)
- [First-time setup](#first-time-setup)
- [Using the web interface](#using-the-web-interface)
- [Settings reference](#settings-reference)
- [Running without Unraid](#running-without-unraid)
- [Updating and removing](#updating-and-removing)
- [Troubleshooting](#troubleshooting)
- [Privacy and security](#privacy-and-security)
- [Limitations](#limitations)
- [Support](#support)
- [Development](#development)
- [Licence](#licence)

## How it works

1. Every few seconds Deluge Carousel asks the Deluge web UI what each torrent is doing.
2. It averages each download's speed over a window, 10 minutes by default. A torrent is not judged until it has been downloading for the whole window.
3. A torrent is moved to the back of the queue when all of these are true:
   - it averaged under the slow speed (20 KiB/s by default)
   - another torrent is queued and waiting
   - your line is not already busy (only if a line speed is set)
4. Deluge's own queue then stops it and starts the next torrent in line.

The slowest go first, and only as many as there are torrents waiting, up to 3 at
a time. A moved torrent gets another turn when it reaches the front of the queue
again.

## Requirements

- Deluge 2 with the web UI enabled, on this server or another one you can reach.
- A limit on active downloads in Deluge (see below).
- Unraid 6.12 or newer, or any machine that runs Docker.

## Install on Unraid

### From Community Applications

Open the **Apps** tab, search for **Deluge Carousel** and click **Install**. Then
fill in **Deluge web URL** and **Deluge web password** and click **Apply**.

### By hand, if it is not listed in Apps yet

1. Open the Unraid terminal and fetch the template:

   ```bash
   wget -O /boot/config/plugins/dockerMan/templates-user/my-delugecarousel.xml https://raw.githubusercontent.com/RayMunro/HackerHog/main/templates/delugecarousel.xml
   ```

2. On the **Docker** tab choose **Add Container** and select **delugecarousel** from the template list.
3. Fill in **Deluge web URL** and **Deluge web password**, then click **Apply**.

Open the WebUI from the container's menu, or go to `http://YOUR-SERVER-IP:8113`.

The template maps `/mnt/user/appdata/delugecarousel` to `/config`, where the
speed you set on the web page is kept. If you installed version 1.0, edit the
container, choose **Add another Path**, and map that folder to `/config`.

## First-time setup

**1. Set up the Deluge queue.** In the Deluge web UI, under Preferences > Queue:

- **Total active downloading**: a real number, such as 5. With "unlimited" (-1)
  nothing waits in the queue, so there is nothing to swap in.
- **Total active**: at least that number plus the torrents you expect to seed.

Torrents must be **Auto Managed** (the Deluge default) to be moved.

**2. Point Deluge Carousel at Deluge.** Use the address you open the Deluge web
UI with, such as `http://192.168.1.10:8112`. Use the server's IP address, not
`localhost`, which inside a container means the container itself. If Deluge runs
in a VPN container, use the address and port that its web UI is published on.

**3. Watch a dry run.** Deluge Carousel starts in **dry run**: it shows what it
would move but changes nothing. Leave it for longer than the window, then read
the **Activity** list. A torrent that stays slow is listed again after each
window.

**4. Go live.** When the choices look right, edit the container, set **Dry run**
to `false` and click **Apply**.

## Using the web interface

| Part | What it shows |
| --- | --- |
| Top right | Whether Deluge can be reached, and whether this is a dry run |
| Tiles | Current download and upload speed, active and waiting torrents, and how many have been moved since the container started |
| Download speed | The last hour. Point at the line for a value, or open **Show as a table** |
| Downloading | Each active download, its current and average speed, seeds, and what will happen to it |
| Up next | The queue, in order (first 50) |
| Activity | Recent moves, or what would have moved in a dry run |

The **What happens** column reads:

| Status | Meaning |
| --- | --- |
| Measuring, decides in ... | Not yet downloading for a whole window |
| Fast enough, stays | Averaging at or above the slow speed |
| Slow, moves shortly | Slow, with a torrent waiting to take its place |
| Slow, but nothing is waiting | Slow, but moving it would gain nothing |
| Moved to the back / Would move (dry run) | What just happened |
| Left alone: excluded by label | It has your excluded label |
| Left alone: not auto managed | Deluge's queue does not control it |

**Rotation threshold:** type a speed, choose **KiB/s** or **MiB/s** and click **Save**. It applies at
the next check, with no restart. It is kept in `/config/settings.json` and used
instead of the container's **Slow below** setting, until you change that setting.
Other settings are changed in the container.

## Settings reference

| Template field | Variable | Default | Meaning |
| --- | --- | --- | --- |
| Deluge web URL | `DELUGE_URL` | `http://localhost:8112` | Address of the Deluge web UI |
| Deluge web password | `DELUGE_PASSWORD` | | Deluge web UI password (required) |
| Dry run | `DRY_RUN` | `true` | Only report what would happen |
| Slow below (KiB/s) | `MIN_SPEED_KBPS` | `20` | Average speed below this is slow |
| Minutes before rotating | `STALL_MINUTES` | `10` | The window a torrent is judged over |
| Line speed (Mbps) | `LINE_SPEED_MBPS` | `0` | Your download line speed. 0 turns the busy check off |
| Busy percent | `BUSY_PERCENT` | `80` | Share of the line speed that counts as busy |
| Max rotations per check | `MAX_ROTATIONS` | `3` | Most torrents moved in one check |
| Check every (seconds) | `CHECK_SECONDS` | `10` | Time between checks, at least 5 |
| Exclude label | `EXCLUDE_LABEL` | | Torrents with this label are never moved (needs Deluge's Label plugin) |
| | `WEB_PORT` | `8113` | Port inside the container. Leave as is under Docker |

To reach the web interface on a different port, change the host side of **Web
interface port** in the template.

## Running without Unraid

Using the published image:

```bash
docker run -d --name delugecarousel --restart unless-stopped -p 8113:8113 \
  -e DELUGE_URL=http://192.168.1.10:8112 -e DELUGE_PASSWORD=yourpassword \
  ghcr.io/raymunro/delugecarousel:latest
```

With Docker Compose:

```yaml
services:
  delugecarousel:
    image: ghcr.io/raymunro/delugecarousel:latest
    restart: unless-stopped
    ports:
      - "8113:8113"
    environment:
      DELUGE_URL: http://192.168.1.10:8112
      DELUGE_PASSWORD: yourpassword
      DRY_RUN: "true"
```

Building it yourself:

```bash
docker build -t delugecarousel .
```

It also runs with plain Python 3.10 or newer and no extra packages:

```bash
DELUGE_URL=http://192.168.1.10:8112 DELUGE_PASSWORD=yourpassword python3 carousel.py
```

## Updating and removing

**Update:** on the Unraid **Docker** tab, use **Check for Updates**, then
**update** on the container. Your settings are kept.

**Remove:** remove the container and, if you like, its appdata folder. Torrents
stay in Deluge in their current queue order.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Deluge rejected the web UI password` | Use the password for the Deluge **web** UI, not the daemon. |
| `Connection refused` or a timeout | Check the URL and port. Use the server's IP address, not `localhost`. |
| `The Deluge web UI has no daemon configured` | Open the Deluge web UI and add your daemon in the Connection Manager. |
| `The Deluge web UI could not connect to its daemon` | Check that the Deluge daemon is running. |
| Warning about no active download limit | Set **Total active downloading** in Deluge to a number. |
| Nothing is ever moved | Check that Dry run is `false`, that torrents are waiting in the queue, and that they are Auto Managed. |
| Every torrent says "Slow, but nothing is waiting" | All your downloads are already active. Lower **Total active downloading**, or add more torrents. |
| Torrents are moved too eagerly | Raise **Minutes before rotating** or lower **Slow below**. |
| Nothing is moved while the line is busy | This is intended. Set **Line speed** to 0 to turn the check off. |
| The chart and activity list are empty after a restart | They are kept in memory only. |

The container log has the same errors and a line for every move:

```bash
docker logs delugecarousel
```

## Privacy and security

- Deluge Carousel talks only to your Deluge web UI. It sends nothing anywhere else.
- The only change it makes to your torrents is moving them to the back of the queue.
- The web interface has **no password**, shows torrent names and lets anyone who can open it change the rotation threshold. Keep it on your home network and do not expose it to the internet.
- The Deluge password is stored in the container template, as with other Unraid containers.
- The container mounts only its `/config` folder. It starts as root to take ownership of that folder, then runs as `PUID:PGID` (99:100).

## Limitations

- Written for Deluge 2.
- If the Deluge web UI is not connected to a daemon, the first one it lists is used.
- Speed history and the activity list are lost when the container restarts.
- The chart shows download speed only.

## Support

Report bugs and ask for features on the
[issues page](https://github.com/RayMunro/delugecarousel/issues). Please include
the version (shown under About on the web page) and the container log, with any
private torrent names removed.

Changes in each version are listed in [CHANGELOG.md](CHANGELOG.md).

## Development

```bash
python3 -m unittest -v
```

The tests run against a mock Deluge web UI and need nothing installed.

| File | Purpose |
| --- | --- |
| `carousel.py` | The Deluge client, the rotation rules and the web server |
| `web.html` | The web interface |
| `test_carousel.py` | Tests |
| `Dockerfile`, `.github/workflows/docker.yml` | Image build and publishing |

The Unraid template lives in the [HackerHog](https://github.com/RayMunro/HackerHog)
repository (`templates/delugecarousel.xml`).

## Licence

Copyright © 2026 Ray Munro.

Deluge Carousel is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It comes with no warranty. See [LICENSE](LICENSE).

Deluge Carousel is an independent project and is not affiliated with the Deluge
project. Other components are listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
