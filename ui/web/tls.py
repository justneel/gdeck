"""Self-signed certificate for the web server's HTTPS port (job-files share, upload page).

The touchscreen makes its own certificate with the system `openssl` (nothing to install), so a Mac
still shows "not trusted" until the owner trusts it, but the traffic is encrypted. The certificate
names the touchscreen's current IP addresses and host name; it is made again when an address it
doesn't cover shows up (DHCP change) or when it is close to expiring.
"""
import os
import subprocess
import time

DAYS = 397
RENEW_BEFORE_S = 30 * 86400


def _names(ips, hostname):
    return sorted(set("IP:%s" % ip for ip in ips) | {"IP:127.0.0.1", "DNS:%s" % hostname,
                                                    "DNS:localhost"})


def ensure_cert(cert_dir, ips, hostname, run=None, now=time.time):
    """(cert_path, key_path) ready to use, or None if openssl failed. Never raises."""
    run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, timeout=60).returncode)
    cert, key = os.path.join(cert_dir, "cert.pem"), os.path.join(cert_dir, "key.pem")
    side = os.path.join(cert_dir, "names.txt")
    names = _names(ips, hostname)
    try:
        os.makedirs(cert_dir, mode=0o700, exist_ok=True)
        if os.path.exists(cert) and os.path.exists(key) and os.path.exists(side):
            have = open(side).read().split()
            fresh = now() - os.path.getmtime(cert) < (DAYS * 86400 - RENEW_BEFORE_S)
            if fresh and set(names) <= set(have):
                return cert, key
        cmd = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
               "-days", str(DAYS), "-subj", "/CN=%s" % hostname, "-keyout", key, "-out", cert,
               "-addext", "subjectAltName=" + ",".join(names),
               "-addext", "extendedKeyUsage=serverAuth"]
        if run(cmd) != 0 or not (os.path.exists(cert) and os.path.exists(key)):
            return None
        os.chmod(key, 0o600)
        with open(side, "w") as f:
            f.write("\n".join(names) + "\n")
        return cert, key
    except (OSError, subprocess.SubprocessError):
        return None
