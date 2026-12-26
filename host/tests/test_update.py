"""Updater tests: releases, unpacking, the swap, ui/run.sh's way back, the package builder.

    python3 host/tests/test_update.py
"""
import functools
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from host.update import install as I  # noqa: E402
from host.update import releases as R  # noqa: E402
from host.update.updater import Updater  # noqa: E402
from tools import build_release as B  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"
APP = "import sys\nif __name__ == '__main__':\n    print('app %s')\n    sys.exit(%d)\n"


def source(name):
    with open(os.path.join(ROOT, name)) as f:
        return f.read()


def tree(version, time=100, code=0, app=None):
    """A tiny gDeck: {name: (data, mode)}, with the real updater and run.sh (on this Python)."""
    files = {"ui/__init__.py": "", "ui/app.py": app or APP % (version, code), "comm/__init__.py": "",
             "comm/v.py": "V = %r\n" % version, "VERSION": version + "\n",
             "release.json": json.dumps({"version": version, "commit": COMMIT, "time": time})}
    for name in ("host/__init__.py", "host/update/__init__.py", "host/update/install.py",
                 "host/update/releases.py", "host/update/updater.py"):
        files[name] = source(name)
    out = {n: (d.encode(), 0o644) for n, d in files.items()}
    out["ui/run.sh"] = (source("ui/run.sh").replace("/usr/bin/python3", sys.executable).encode(), 0o755)
    return out


def write_tree(root, files):
    for name, (data, mode) in files.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, mode)


def pack(files, extra=()):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, (data, mode) in files.items():
            t = tarfile.TarInfo(name)
            t.size, t.mode = len(data), mode
            tar.addfile(t, io.BytesIO(data))
        for t in extra:
            tar.addfile(t)
    return raw.getvalue()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_a):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="gdeck-update-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, self.conf = os.path.join(self.tmp, "gdeck"), os.path.join(self.tmp, "conf")
        self.site = os.path.join(self.tmp, "site")
        for d in (self.root, self.conf, self.site):
            os.makedirs(d)
        write_tree(self.root, tree("v1.0.0"))
        os.makedirs(os.path.join(self.root, "launcher"))
        self.put("launcher/launch.sh", "launcher")
        self.settings("one")
        self.up = Updater(self.conf, self.root)

    def put(self, name, text):
        with open(os.path.join(self.root, name), "w") as f:
            f.write(text)

    def read(self, *name):
        with open(os.path.join(self.root, *name)) as f:
            return f.read()

    def settings(self, text=None):
        path = os.path.join(self.conf, "settings.json")
        if text is None:
            with open(path) as f:
                return f.read()
        with open(path, "w") as f:
            f.write(text)

    def serve(self):
        srv = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(Quiet, directory=self.site))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        os.environ["GDECK_UPDATE_URL"] = "http://127.0.0.1:%d" % srv.server_port
        self.addCleanup(os.environ.pop, "GDECK_UPDATE_URL")
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def publish(self, version, channel=R.STABLE, files=None, **change):
        data = pack(files or tree(version, time=change.get("time", 200)))
        m = {"format": 1, "version": version, "channel": channel, "commit": "f" * 40, "time": 200,
             "package": "gdeck-%s.tar.gz" % version.replace(" ", "-"), "size": len(data),
             "sha256": hashlib.sha256(data).hexdigest(), "notes": "New things"}
        m.update(change)
        d = os.path.join(self.site, "latest/download" if channel == R.STABLE else "download/development")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, m["package"]), "wb") as f:
            f.write(data)
        with open(os.path.join(d, R.MANIFEST), "w") as f:
            json.dump(m, f)
        return m

    def update(self, files):
        """Stage and swap in a version without the network."""
        os.makedirs(I.work_dir(self.root), exist_ok=True)
        path = os.path.join(self.tmp, "p.tar.gz")
        with open(path, "wb") as f:
            f.write(pack(files))
        I.stage_package(self.root, path)
        self.up.install()

    def start(self):
        return subprocess.run(["bash", os.path.join(self.root, "ui", "run.sh")],
                              capture_output=True, text=True, timeout=60)


class Releases(Base):
    def test_full_update(self):
        self.serve()
        self.publish("v1.1.0")
        rel = self.up.check(R.STABLE)
        self.assertEqual((rel.version, rel.notes, self.up.compare(rel)), ("v1.1.0", "New things", "newer"))
        seen = []
        self.up.prepare(rel, seen.append)
        self.assertEqual(seen[-1], rel.size)
        self.assertEqual(self.up.version(), "v1.0.0")          # nothing in use changed yet
        self.up.install()
        self.assertEqual((self.up.version(), self.up.previous()), ("v1.1.0", "v1.0.0"))
        self.assertIn("v1.1.0", self.read("comm", "v.py"))
        self.assertEqual(self.read("launcher", "launch.sh"), "launcher")
        self.assertTrue(self.up.on_trial())
        self.assertEqual(self.up.compare(rel), "same")
        self.assertFalse(os.path.exists(I.work_dir(self.root, "download.tar.gz")))

    def test_development_and_going_back_to_stable(self):
        self.serve()
        self.publish("dev 2026-12-26 9e0cfcf", R.DEVELOPMENT)
        self.publish("v0.9.0", time=50)
        self.assertEqual(self.up.compare(self.up.check(R.DEVELOPMENT)), "newer")
        self.assertEqual(self.up.compare(self.up.check(R.STABLE)), "older")
        self.publish("v1.0.1", commit=COMMIT)
        self.assertEqual(self.up.compare(self.up.check(R.STABLE)), "same code")

    def test_no_release(self):
        self.serve()
        with self.assertRaisesRegex(R.UpdateError, "no development release"):
            self.up.check(R.DEVELOPMENT)

    def test_no_network(self):
        os.environ["GDECK_UPDATE_URL"] = "http://127.0.0.1:9"
        self.addCleanup(os.environ.pop, "GDECK_UPDATE_URL")
        with self.assertRaisesRegex(R.UpdateError, "reach GitHub"):
            self.up.check(R.STABLE)

    def test_damaged_download(self):
        self.serve()
        self.publish("v1.1.0", sha256="0" * 64)
        with self.assertRaisesRegex(R.UpdateError, "checksum"):
            self.up.prepare(self.up.check(R.STABLE))
        self.assertFalse(os.path.exists(I.work_dir(self.root, "staged")))
        self.assertEqual(self.up.version(), "v1.0.0")

    def test_bad_manifests(self):
        self.serve()
        for change in ({"package": "../../x.tar.gz"}, {"size": 1 << 40}, {"size": True},
                       {"sha256": "x"}, {"time": "1"}, {"channel": "development"}, {"notes": None},
                       {"format": 2}, {"commit": ""}):
            good = self.publish("v1.1.0")
            with open(os.path.join(self.site, "latest/download", R.MANIFEST), "w") as f:
                json.dump(dict(good, **change), f)
            with self.assertRaises(R.UpdateError, msg=str(change)):
                self.up.check(R.STABLE)

    def test_package_of_another_version(self):
        self.serve()
        self.publish("v1.1.0", files=tree("v1.2.0"))
        with self.assertRaisesRegex(I.InstallError, "isn't the version"):
            self.up.prepare(self.up.check(R.STABLE))

    def test_unknown_age_and_source_checkout(self):
        self.serve()
        self.publish("v1.1.0")
        self.put("VERSION", "2026-12-26 abc (tools/pi.sh)")    # release.json is from something else
        self.assertEqual(self.up.compare(self.up.check(R.STABLE)), "unknown")
        self.assertIsNone(self.up.unavailable())
        os.mkdir(os.path.join(self.root, ".git"))
        self.assertIn("git", self.up.unavailable())


class Packages(Base):
    def refused(self, files, extra=()):
        os.makedirs(I.work_dir(self.root), exist_ok=True)
        path = os.path.join(self.tmp, "p.tar.gz")
        with open(path, "wb") as f:
            f.write(pack(files, extra))
        with self.assertRaises(I.InstallError):
            I.stage_package(self.root, path)
        self.assertFalse(os.path.exists(I.work_dir(self.root, "staged")))
        self.assertEqual(self.up.version(), "v1.0.0")

    def test_unexpected_members(self):
        for name in ("../evil", "ui/../../evil", "/ui/evil", "launcher/launch.sh", "evil", "ui//x"):
            self.refused(dict(tree("v2.0.0"), **{name: (b"x", 0o644)}))
        link = tarfile.TarInfo("ui/link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc"
        self.refused(tree("v2.0.0"), [link])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil")))

    def test_versions_that_cannot_start(self):
        self.refused(tree("v2.0.0", app="import nothing_like_this\n"))
        self.refused(tree("v2.0.0", app="def broken(:\n"))
        self.refused(dict(tree("v2.0.0"), **{"ui/run.sh": (b"if then\n", 0o755)}))
        self.refused(dict(tree("v2.0.0"), **{"ui/run.sh": (b"true\n", 0o644)}))
        files = tree("v2.0.0")
        del files["host/__init__.py"], files["host/update/updater.py"]
        self.refused(files)

    def test_not_a_package(self):
        os.makedirs(I.work_dir(self.root), exist_ok=True)
        path = os.path.join(self.tmp, "p.tar.gz")
        with open(path, "wb") as f:
            f.write(b"hello")
        with self.assertRaises(I.InstallError):
            I.stage_package(self.root, path)


class FirstStart(Base):
    """ui/run.sh, really run."""

    def went_back(self, p, app="app v1.0.0"):
        self.assertIn(app, p.stdout)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.up.version(), "v1.0.0")
        self.assertIn("v1.0.0", self.read("comm", "v.py"))
        self.assertEqual(self.settings(), "one")
        self.assertFalse(self.up.on_trial())

    def test_normal_start(self):
        self.assertEqual(self.start().stdout, "app v1.0.0\n")

    def test_new_version_that_fails_goes_back(self):
        self.update(tree("v2.0.0", code=1))
        self.settings("changed by v2")
        self.went_back(self.start())
        self.assertRegex(self.up.take_result(), "v2.0.0 didn't start.*v1.0.0")
        self.assertEqual(self.up.take_result(), "")
        self.assertEqual(self.start().stdout, "app v1.0.0\n")

    def test_closed_early_by_the_user_tries_again(self):
        self.update(tree("v2.0.0"))
        self.assertEqual(self.start().stdout, "app v2.0.0\n")
        self.assertEqual(self.start().stdout, "app v2.0.0\n")
        self.assertEqual(self.up.version(), "v2.0.0")

    def test_kept_after_confirm_even_if_it_fails_later(self):
        app = ("import sys\nif __name__ == '__main__':\n"
               "    from host.update.updater import Updater\n    Updater('x').confirm()\n    sys.exit(4)\n")
        self.update(tree("v2.0.0", app=app))
        self.assertEqual(self.start().returncode, 4)
        self.assertEqual(self.up.version(), "v2.0.0")
        self.assertFalse(self.up.on_trial())

    def test_power_cut_while_it_hung(self):
        self.update(tree("v2.0.0"))
        self.put(".update/trial", "started\n")
        self.went_back(self.start())

    def test_power_cut_during_the_swap(self):
        self.update(tree("v2.0.0"))
        self.put(".update/trial", "swapping\n")
        prev = os.path.join(self.root, ".update", "previous")
        shutil.rmtree(os.path.join(self.root, "comm"))         # half and half
        shutil.copytree(os.path.join(prev, "comm"), os.path.join(self.root, "comm"))
        self.went_back(self.start())

    def test_restore_that_was_cut_off_runs_again(self):
        self.update(tree("v2.0.0", code=1))
        self.put(".update/trial", "started\n")
        os.makedirs(os.path.join(self.root, ".update", "restore", "ui"))
        shutil.rmtree(os.path.join(self.root, "host"))
        self.went_back(self.start())

    def test_a_failing_swap_puts_everything_back(self):
        real, calls = I._exchange, []

        def flaky(a, b):
            calls.append(b)
            if len(calls) == 2:
                raise OSError("disk full")
            real(a, b)
        I._exchange = flaky
        self.addCleanup(setattr, I, "_exchange", real)
        with self.assertRaisesRegex(I.InstallError, "disk full"):
            self.update(tree("v2.0.0"))
        self.assertGreater(len(calls), 2)
        self.went_back(self.start())


class GoingBack(Base):
    def test_previous_version_with_or_without_its_settings(self):
        self.update(tree("v2.0.0", time=300))
        self.up.confirm()
        self.settings("two")
        saved, _day = self.up.saved_settings("v1.0.0")
        self.assertIsNone(self.up.saved_settings("v3.0.0"))
        self.up.prepare_previous()
        self.up.install(saved)
        self.assertEqual((self.up.version(), self.up.previous()), ("v1.0.0", "v2.0.0"))
        self.assertEqual(self.settings(), "one")
        self.up.confirm()
        self.up.prepare_previous()                              # and forward again
        self.up.install()
        self.assertEqual((self.up.version(), self.settings()), ("v2.0.0", "one"))
        with open(self.up.saved_settings("v2.0.0")[0]) as f:
            self.assertEqual(f.read(), "two")

    def test_nothing_to_go_back_to(self):
        os.makedirs(I.work_dir(self.root))
        with self.assertRaises(I.InstallError):
            self.up.prepare_previous()


class Builder(Base):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo")
        write_tree(self.repo, dict(tree("x"), **{"LICENSE": (b"GPL", 0o644),
                                                 "ui/tests/test_x.py": (b"", 0o644),
                                                 "launcher/launch.sh": (b"", 0o644)}))
        for name in ("VERSION", "release.json"):
            os.remove(os.path.join(self.repo, name))
        self.git("init", "-q")
        self.git("add", "ui", "comm", "host", "LICENSE", "launcher")
        self.git("commit", "-qm", "First")

    def git(self, *a):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *a], check=True)

    def test_build(self):
        out = os.path.join(self.tmp, "out")
        dev = B.build(R.DEVELOPMENT, None, out, self.repo)
        self.assertRegex(dev["version"], r"^dev \d{4}-\d\d-\d\d [0-9a-f]{7}$")
        self.assertEqual(dev["notes"], "Latest changes:\n- First")
        self.assertEqual(dev, B.build(R.DEVELOPMENT, None, out, self.repo))     # reproducible
        self.git("tag", "-a", "v1.2.3", "-m", "Big one", "-m", "Details")
        rel = B.build(R.STABLE, "v1.2.3", out, self.repo)
        self.assertEqual(rel["notes"], "Big one\n\nDetails")
        self.git("commit", "-qm", "Second", "--allow-empty")
        self.assertEqual(B.build(R.DEVELOPMENT, None, out, self.repo)["notes"],
                         "Changes since v1.2.3:\n- Second")
        with tarfile.open(os.path.join(out, rel["package"])) as tar:
            names = tar.getnames()
        self.assertEqual({n.split("/")[0] for n in names},
                         {"ui", "comm", "host", "LICENSE", "VERSION", "release.json"})
        self.assertFalse([n for n in names if "tests" in n])
        self.git("tag", "v1.2")
        with self.assertRaises(R.UpdateError):
            B.build(R.STABLE, "v1.2", out, self.repo)

    def test_the_real_app_installs_and_passes_its_checks(self):
        """This repo's last commit, once it has the updater: unpacked and checked as on the Pi."""
        out = os.path.join(self.tmp, "real")
        m = B.build(R.DEVELOPMENT, None, out)
        os.makedirs(I.work_dir(self.root))
        I.unpack(os.path.join(out, m["package"]), os.path.join(self.tmp, "x"))
        if os.path.isdir(os.path.join(self.tmp, "x", "host", "update")):
            I.check(os.path.join(self.tmp, "x"))


if __name__ == "__main__":
    unittest.main()
