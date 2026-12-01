"""Setup > Network, without GTK: this Pi's addresses (and the web upload address), and Wi-Fi via
NetworkManager's nmcli, run with sudo like RTS-X (the rtcnc user has NOPASSWD
sudo on the factory image). Command runner is injectable for tests.
"""
import socket
import subprocess

SHARE_PATH = "/cnc/"      # ui.web.dav.PREFIX + "/"


def _run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def split_terse(line):
    """nmcli -t output: ':' separated, '\\:' escapes a colon inside a field."""
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


class Network:
    def __init__(self, run=_run, sudo=True):
        self.run = run
        self.pre = ["sudo", "-n"] if sudo else []
        self.web_port = 80          # the app sets the upload page's real port (None = not running)
        self.tls_port = None        # the app sets the HTTPS port once it is serving (None = no HTTPS)

    def hostname(self):
        return socket.gethostname()

    def addresses(self):
        """[(interface, ipv4)] except loopback."""
        rc, out, _ = self.run(["ip", "-4", "-o", "addr", "show"])
        res = []
        if rc == 0:
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[2] == "inet" and parts[1] != "lo":
                    res.append((parts[1], parts[3].split("/")[0]))
        return res

    def upload_urls(self):
        if not self.web_port:
            return []
        suffix = "" if self.web_port == 80 else ":%d" % self.web_port
        return ["http://%s%s/" % (ip, suffix) for _iface, ip in self.addresses()]

    def share_urls(self):
        """Addresses for Finder > Connect to Server (the job-files share rides on the same server)."""
        urls = [u.rstrip("/") + SHARE_PATH for u in self.upload_urls()]
        if self.web_port and self.tls_port:
            urls += ["https://%s:%d%s" % (ip, self.tls_port, SHARE_PATH)
                     for _iface, ip in self.addresses()]
        return urls

    def wifi_list(self, rescan=False):
        """[{ssid, signal, secure, active}] strongest first, one entry per SSID."""
        cmd = self.pre + ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "device", "wifi",
                          "list"] + (["--rescan", "yes"] if rescan else [])
        rc, out, err = self.run(cmd)
        if rc != 0:
            raise OSError((err or out or "nmcli failed").strip())
        best = {}
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) < 4 or not f[1]:
                continue
            try:
                sig = int(f[2])
            except ValueError:
                sig = 0
            item = {"ssid": f[1], "signal": sig, "secure": f[3] not in ("", "--"),
                    "active": f[0] == "yes"}
            old = best.get(f[1])
            if old is None or item["active"] or (sig > old["signal"] and not old["active"]):
                best[f[1]] = item
        return sorted(best.values(), key=lambda i: (not i["active"], -i["signal"]))

    def connect(self, ssid, password=None):
        """Returns None or an error message."""
        cmd = self.pre + ["nmcli", "device", "wifi", "connect", ssid]
        if password:
            cmd += ["password", password]
        rc, out, err = self.run(cmd, timeout=45)
        return None if rc == 0 else (err or out or "could not connect").strip()

    def forget(self, ssid):
        rc, out, err = self.run(self.pre + ["nmcli", "connection", "delete", "id", ssid])
        return None if rc == 0 else (err or out).strip()
