# Releases and updates

gDeck updates itself from this repository's GitHub releases. **Setup** > **Updates** shows the installed
version and offers two kinds:

| Kind | What it is | Version shown |
| --- | --- | --- |
| Stable | The newest release tagged `v1.2.3` | `v1.2.3` |
| Development | The top of `main`, if its tests passed | `dev 2026-12-26 9e0cfcf` (date and commit) |

## Make a release

`.github/workflows/release.yml` runs every test on Debian 12, the touchscreen's system, and then publishes.

- **Development:** push to `main`. The workflow replaces the package in the **Development** pre-release and
  moves its `development` tag. If a test fails, the last good package stays. Don't move that tag by hand.
- **Stable:** tag a commit on `main` and push the tag. The tag's message becomes the release notes:

  ```bash
  git tag -a v1.0.0 -m "First release" -m "What changed, one line for each change."
  ```

  ```bash
  git push origin v1.0.0
  ```

To see what a release would hold without publishing it, run
`python3 tools/build_release.py development /tmp/release`.

## What's in a release

- `gdeck-<version>.tar.gz`: `ui/`, `comm/` and `host/` without tests, the license, `VERSION`, and
  `release.json` (version, commit, and commit time).
- `gdeck.json`: the version, notes, package name, size, and SHA-256 checksum. gDeck reads this first.

The checksum finds a damaged download. The packages aren't signed: whoever can publish releases in this
repository decides what gDeck installs.

## How an update installs

The code is in `host/update/`. The page in `ui/settings/updates.py` only calls it.

1. Nothing happens without a tap. **Check for updates** only reads `gdeck.json`.
2. **Install** works only while the machine is idle and no job is running or held. gDeck checks this again
   after the download.
3. gDeck checks the size and checksum, unpacks the package next to the running version, and refuses anything
   that isn't a plain file under the three folders. It then compiles the new version and loads the app once
   to see that it works with this computer's Python and libraries.
4. It keeps a complete copy of the running version and `settings.json`, swaps the three folders, and restarts.
   Nothing else in gDeck's folder changes.
5. The first start is a trial. After 20 seconds, or when you shut down from **Exit**, gDeck keeps the new
   version. If it stops with an error before that, or the power goes off, `ui/run.sh` puts the previous
   version and its settings back, and gDeck says so at the next start.

If the power goes off in the middle of the swap, the next start also puts the previous version back.

## Go back

**Go back** returns to the version before the last update. Choosing **Stable** after a development version
can also be a step back, and the page says so.

An older gDeck drops the settings that it doesn't know. For this reason, gDeck keeps the settings last used
with each version in `~/.config/gdeck/versions/`, and offers them when you install an older one. They
replace all current settings, including machine setup, tools, and saved zeros. Clear the checkbox to keep the
current ones.

`tools/pi.sh deploy` still installs a checkout directly. Its version shows as
`<date> <commit> (tools/pi.sh)`, and **Updates** can replace it.
