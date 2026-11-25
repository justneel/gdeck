# Web interface v2 (2026-11-25, built; fake controller only)

Forum requests (Home Assistant patch for RTS-X, "remote UI needs a kill switch", file manager
asks) and the owner's "more robust web interface". Today `ui/web/server.py` is **upload only**
(owner's decision 2026-11-15): drop files, optionally load them, see state + file list.

Ground rule kept from that decision: **nothing on the page starts motion.** Starting a job,
jogging, homing, probing, zeroing and settings stay on the touchscreen, where someone is standing
at the machine. The page can only *stop* things or change files.

## Phase 1: files (no machine control)

| Feature | Notes |
| --- | --- |
| Folders: browse, create, rename, delete | Same `~/gcode` tree the Files screen shows (`ui/files/logic.py`) |
| Files: rename, move to a folder (drag or "Move to…"), multi-select | Forum: multi-select move, folder uploads |
| Delete → gDeck trash; trash view with Restore / Delete forever | Same `F.Trash` as the touchscreen |
| Upload a whole folder (keeps its subfolders) | Forum request; `webkitdirectory` input + relative paths |
| Download a file | |
| File info: size, lines, size of the cut, estimated time, tools, problems | Same as the Files card (`toolpath.build`, `translate_program`) |
| "Load on the touchscreen" per file | Only when nothing is running (as uploads today) |
| Delete key / keyboard shortcuts | Forum |

## Phase 2: live status

| Feature | Notes |
| --- | --- |
| State, work + machine position, units, WCS, tool in the spindle | `/api/status`, polled about once a second |
| Running job: file, line / total, %, elapsed, time left, current operation | `RunPanel.progress()` |
| Feed / spindle actual + overrides, spindle load % | |
| Top-view toolpath with the done part greyed | Segments from the loaded `Toolpath`, drawn in a `<canvas>` |
| "Needs you" banner: tool change waiting, M0 pause (with its message), error, job finished | From the Run card (`RunPanel.current_prompt()`) |
| Browser notification + sound for those, and "tool change waiting > 1 min" | Notification API works only on `localhost` / HTTPS; on plain http to the Pi the tab shows a banner + sound instead (see decision 3) |

## Phase 3: stop buttons only

| Feature | Notes |
| --- | --- |
| Hold and Abort while a job runs | Same as the Run screen's buttons (`RunPanel.hold` / `abort`), confirmed on the page |
| Resume after Hold | **Owner's call** (decision 1): resuming restarts motion |

**Not an E-stop.** Abort over Wi-Fi depends on the network, the Pi and gDeck all working. The
page says so next to the button; the red mushroom stays the real stop.

## Phase 4 (optional): automation API

Plain JSON for Home Assistant / scripts, no MQTT broker needed: `GET /api/status` (as above, plus
outputs and inputs), `GET /api/events` (Server-Sent Events: job started / finished / tool change
waiting / M0 / error) so HA can switch dust collection or send a phone alert. Output control
(dust collector, vacuum) only while no job runs, or never: owner's call.

## Not in scope

Start / jog / home / probe / zero / settings from the web; USB camera stream (gDeck doesn't use
the camera yet); MQTT client; a copy of stock RTS-X's remote UI.

## How (implementation notes)

- Stays stdlib `http.server` on port 8000 / 80 like today; the page is one HTML file with inline
  JS (no CDN: the forum complained about stock's web UI fetching from gstatic). The DAV share is
  untouched.
- Every action goes through `Bridge.call` onto the GTK main thread, the same path uploads use, so
  the page and the touchscreen never race. File operations reuse `ui/files/logic.py`; nothing new
  touches the machine except Hold / Abort.
- Path handling as in `dav.py`: no `..`, symlinks resolved, must stay inside `~/gcode`.
- Tests in `ui/tests/test_screens.py` (WebTests) through the real server, like ShareTests.

## Decisions (owner, 2026-11-25: "use your picks")

1. No remote Resume: Hold and Abort only.
2. Anyone on the home network, no PIN (as the upload page and the share).
3. Alerts: banner, page title and a beep in an open tab ("Sound on" button: browsers only play
   sound after a click). No HTTPS, so no system notifications.
4. Phase 4 built; outputs switch from the API only while no job or routine runs.
5. Order: status and stop buttons, then files, then the API (all in the first version).

## As built

- `ui/web/api.py` (`WebApi`, no HTTP, tested directly and through the server), `ui/web/page.py`
  (the page), `ui/web/server.py` (routes, listed in its docstring). The app feeds it Machine events
  and a tick per refresh (`ui/app.py`).
- Toolpath: `/api/toolpath.bin` sends the loaded file's segments as float32 / int32 / uint8 arrays
  (about 21 bytes a segment, cached per file); the page draws cuts in blue, the done part grey
  (by file line), rapids dashed, the bit orange.
- Files: paths are relative to `~/gcode`; `..`, hidden names and symlinks out are refused. The
  running file (or a folder holding it) can't be moved, renamed or deleted; renaming or moving the
  loaded file keeps it loaded. Delete goes to the gDeck trash.
- POSTs need the header `X-gDeck: 1` (no CORS is ever allowed, so another website can't use your
  browser to abort a job). HA example: `rest_command` with that header for `/api/abort`, a
  `rest` sensor on `/api/status`.
- Unverified on the Pi: load of a 1 s status poll per open tab, SSE through the port-80 redirect,
  folder upload from Safari / Chrome on the owner's Mac and phone.
