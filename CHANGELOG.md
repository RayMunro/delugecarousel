# Changelog

## 1.2.0 (2026-12-23)

- The rotation threshold can be entered in KiB/s or MiB/s. The page remembers which you chose.

## 1.1.0 (2026-12-23)

- The speed below which a download is rotated can now be set on the web page. It applies without a restart and is kept in `/config`.

## 1.0.0 (2026-12-12)

- First version of Deluge Carousel. Slow and stalled Deluge downloads are moved to the back of the queue so waiting torrents get a turn.
- Web interface showing download and upload speed, the last hour as a chart, what each download is about to do, the queue and recent activity.
- Dry run mode, on by default.
- Docker image for amd64 and arm64, listed in the HackerHog Community Applications repository.
- User guide with screenshot, settings reference and troubleshooting.
