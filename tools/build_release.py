#!/usr/bin/env python3
"""Build a gDeck release from the checked-out commit (.github/workflows/release.yml, docs/releases.md).

    python3 tools/build_release.py stable v1.0.0 <out_dir>
    python3 tools/build_release.py development <out_dir>

Writes the package (ui/, comm/ and host/ as committed, without tests), its manifest gdeck.json, and
notes.md for the release's page on GitHub. The same commit always gives the same package. Notes: the
tag's message for a stable release, the commits since the last stable tag for a development one.
"""
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from host.update import releases as R  # noqa: E402

MAX_COMMITS = 30


def git(*args, root=ROOT):
    return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True).stdout


def notes(channel, version, root=ROOT):
    if channel == R.STABLE:
        if git("cat-file", "-t", version, root=root).decode().strip() == "tag":
            return git("tag", "-l", "--format=%(contents:subject)%0a%0a%(contents:body)", version,
                       root=root).decode().strip()
        return ""
    tags = git("tag", "--merged", "HEAD", "--sort=-v:refname", "-l", "v*", root=root).decode().split()
    span = ["%s..HEAD" % tags[0]] if tags else ["HEAD"]
    log = git("log", "--no-merges", "--format=- %s", "-%d" % MAX_COMMITS, *span,
              root=root).decode().strip()
    return ("Changes since %s:\n" % tags[0] if tags else "Latest changes:\n") + log


def build(channel, version, out, root=ROOT):
    commit, stamp = git("log", "-1", "--format=%H %ct", root=root).decode().split()
    stamp = int(stamp)
    if channel == R.DEVELOPMENT:
        version = "dev %s %s" % (time.strftime("%Y-%m-%d", time.gmtime(stamp)), commit[:7])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(git("archive", "HEAD", "ui", "comm", "host", "LICENSE",
                                             root=root))) as tar:
        for m in tar:
            if m.isfile() and "tests" not in m.name.split("/"):
                files[m.name] = (tar.extractfile(m).read(), 0o755 if m.mode & 0o100 else 0o644)
    info = {"version": version, "commit": commit, "time": stamp}
    files["VERSION"] = ((version + "\n").encode(), 0o644)
    files["release.json"] = ((json.dumps(info) + "\n").encode(), 0o644)
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=stamp) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(files):
            data, mode = files[name]
            t = tarfile.TarInfo(name)
            t.size, t.mode, t.mtime = len(data), mode, stamp
            tar.addfile(t, io.BytesIO(data))
    data = raw.getvalue()
    package = "gdeck-%s.tar.gz" % version.replace(" ", "-")
    text = notes(channel, version, root)
    manifest = dict(info, format=R.FORMAT, channel=channel, package=package, size=len(data),
                    sha256=hashlib.sha256(data).hexdigest(), notes=text)
    R.Release(manifest)                         # what gDeck itself will accept
    os.makedirs(out, exist_ok=True)
    for name, content in ((package, data), (R.MANIFEST, json.dumps(manifest, indent=1).encode()),
                          ("notes.md", ("**%s**\n\n%s\n" % (version, text)).encode())):
        with open(os.path.join(out, name), "wb") as f:
            f.write(content)
    return manifest


def main(argv):
    if len(argv) == 3 and argv[0] == R.STABLE:
        m = build(R.STABLE, argv[1], argv[2])
    elif len(argv) == 2 and argv[0] == R.DEVELOPMENT:
        m = build(R.DEVELOPMENT, None, argv[1])
    else:
        sys.exit(__doc__)
    print("%(version)s: %(package)s, %(size)d bytes" % m)


if __name__ == "__main__":
    main(sys.argv[1:])
