"""gDeck's releases on GitHub: the two channels, a release's manifest, and the downloads.

Each release has a manifest, gdeck.json, next to its package, gdeck-<name>.tar.gz
(tools/build_release.py makes both):

    {"format": 1, "version": "v1.0.0", "channel": "stable", "commit": "<full hash>",
     "time": <commit time, Unix seconds>, "package": "gdeck-v1.0.0.tar.gz", "size": <bytes>,
     "sha256": "<hex>", "notes": "<text>"}

stable       the newest normal release (tag v1.2.3).
development  the top of main: one pre-release on the tag "development", which the workflow replaces
             after every push that passes the tests.

Plain download addresses, not GitHub's API: no account, no rate limit. The package's name is new for
every build, so a manifest never points at another build's package.
"""
import hashlib
import json
import os
import re
import ssl
import urllib.error
import urllib.request

REPO_URL = "https://github.com/justneel/gdeck"
STABLE, DEVELOPMENT = "stable", "development"
CHANNELS = (STABLE, DEVELOPMENT)
MANIFEST = "gdeck.json"
FORMAT = 1
MAX_MANIFEST = 1 << 20
MAX_PACKAGE = 50 << 20
TIMEOUT_S = 20
_VERSION = {STABLE: re.compile(r"v\d+\.\d+\.\d+"),
            DEVELOPMENT: re.compile(r"dev \d{4}-\d\d-\d\d [0-9a-f]{7,40}")}
_PACKAGE = re.compile(r"gdeck-[A-Za-z0-9.-]+\.tar\.gz")


class UpdateError(Exception):
    """Something the user can read."""


class Release:
    """A checked manifest."""

    def __init__(self, data):
        try:
            if data["format"] != FORMAT:
                raise UpdateError("This release needs a newer updater than this gDeck has.")
            self.version, self.channel = data["version"], data["channel"]
            self.commit, self.time = data["commit"], data["time"]
            self.package, self.size = data["package"], data["size"]
            self.sha256, self.notes = data["sha256"], data["notes"]
            ok = (self.channel in CHANNELS and _VERSION[self.channel].fullmatch(self.version)
                  and re.fullmatch(r"[0-9a-f]{40}", self.commit)
                  and type(self.time) is int and self.time > 0
                  and _PACKAGE.fullmatch(self.package)
                  and type(self.size) is int and 0 < self.size <= MAX_PACKAGE
                  and re.fullmatch(r"[0-9a-f]{64}", self.sha256) and isinstance(self.notes, str))
        except (KeyError, TypeError):
            ok = False
        if not ok:
            raise UpdateError("The release's description can't be read.")


def base_url(channel):
    root = os.environ.get("GDECK_UPDATE_URL") or REPO_URL + "/releases"      # tests: a local server
    return root + ("/latest/download/" if channel == STABLE else "/download/development/")


def _open(url):
    req = urllib.request.Request(url, headers={"User-Agent": "gDeck", "Cache-Control": "no-cache"})
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT_S)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise FileNotFoundError(url)
        raise UpdateError("GitHub answered with an error (%d). Try again later." % e.code)
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError):
            raise UpdateError("Couldn't make a secure connection to GitHub. Check that this "
                              "touchscreen's date and time are right.")
        raise UpdateError("Couldn't reach GitHub. Check the network connection.")


def _read(resp, limit, progress=None):
    data = bytearray()
    try:
        while True:
            block = resp.read(1 << 16)
            if not block:
                return bytes(data)
            data += block
            if len(data) > limit:
                raise UpdateError("The download is larger than it should be.")
            if progress:
                progress(len(data))
    except OSError:
        raise UpdateError("The download stopped partway. Try again.")


def fetch(channel):
    """The channel's current Release."""
    try:
        with _open(base_url(channel) + MANIFEST) as r:
            raw = _read(r, MAX_MANIFEST)
    except FileNotFoundError:
        raise UpdateError("There's no %s release yet." % channel)
    except OSError:
        raise UpdateError("Couldn't reach GitHub. Check the network connection.")
    try:
        rel = Release(json.loads(raw))
    except ValueError:
        raise UpdateError("The release's description can't be read.")
    if rel.channel != channel:
        raise UpdateError("The release's description is for another channel.")
    return rel


def download(rel, path, progress=None):
    """The release's package to `path`, size and checksum checked. progress(bytes so far)."""
    try:
        with _open(base_url(rel.channel) + rel.package) as r:
            data = _read(r, rel.size, progress)
    except FileNotFoundError:
        raise UpdateError("This release was just replaced by a newer one. Check for updates again.")
    except OSError:
        raise UpdateError("Couldn't reach GitHub. Check the network connection.")
    if len(data) != rel.size or hashlib.sha256(data).hexdigest() != rel.sha256:
        raise UpdateError("The download is damaged (its checksum is wrong). Try again.")
    with open(path, "wb") as f:
        f.write(data)
