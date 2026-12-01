"""Job-files share: the Pi's job files (~/gcode) as a network drive for a Mac's Finder (WebDAV).

Setup > Network > "Share job files". Off by default. On the Mac: Finder > Go > Connect to Server
(Cmd-K), type http://<pi address>/cnc/ and Connect; no password. Anyone on the network can then
read, add, rename and delete job files while the share is on (same trust as the upload page).

Why WebDAV and not SMB (2026-11-19): the factory Pi image has no Samba (no samba, smbd, ksmbd-tools;
only the cifs *client* and avahi), and nothing on the Pi runs apt. Samba would mean ~25 bookworm
arm64 .debs (~30 MB) shipped in the injector and installed with `sudo dpkg -i`, a root daemon, and
a new ufw rule for port 445: a lasting change to the OS that stock RTS-X never asked for. Finder
mounts WebDAV natively, and this share is ~500 lines of stdlib served by the upload page's own
server (port 8000, reached on 80 via the existing redirect), so nothing is installed, no firewall
rule changes, and nothing runs when our UI isn't running.

What it shares and how:
- Only the job-files folder. URL paths are checked segment by segment ('..', NUL and separators
  refused) and the resolved real path must stay inside it (symlinks can't lead out).
- Finder's own dot files (._name AppleDouble, .DS_Store, ...) never land in ~/gcode (RTS-X would
  list '._part.nc' as a job): any path with a segment starting with '.' lives in a side folder
  (~/.local/share/gdeck/share-meta), mirrored at the same relative path.
- Uploads (PUT, also chunked, which Finder uses) go to a hidden '.<name>.gdeck-part' file and are
  renamed into place only when complete, so a half-copied file never appears under its real name.
  While a PUT runs, or Finder holds a LOCK on a file, `busy_paths()` lists it; the Files screen
  shows it as "copying" and won't load it.
- Delete from the Mac moves real files to the gDeck trash (restorable on the Pi, emptied after
  Setup's trash_days); dot files are deleted outright.
- At least RESERVE_BYTES must stay free on the SD card; larger uploads get 507.

Methods: OPTIONS PROPFIND PROPPATCH GET HEAD PUT DELETE MKCOL MOVE COPY LOCK UNLOCK (class 1+2;
Finder mounts read-only without LOCK). Locks are advisory (one owner, one Mac), not enforced.
"""
import email.utils
import os
import shutil
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

PREFIX = "/cnc"             # http://<pi>/cnc/  -> Finder names the volume "cnc"
PART = ".gdeck-part"
RESERVE_BYTES = 200 * 1024 * 1024
LOCK_SECONDS = 600
MAX_XML = 1024 * 1024
DAV = "DAV:"


class DavError(Exception):
    def __init__(self, code, text=""):
        super().__init__(text or str(code))
        self.code = code


def _httpdate(t):
    return email.utils.formatdate(t, usegmt=True)


def _isodate(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Share:
    def __init__(self, root, meta_dir, trash_put=None, clock=time.time, reserve=RESERVE_BYTES):
        self.root_fn = root if callable(root) else (lambda: root)
        self.meta_dir = meta_dir
        self.trash_put = trash_put      # fn(path) moving a real file/folder to the trash
        self.clock = clock
        self.reserve = reserve
        self._lock = threading.Lock()
        self._writing = {}              # fs path -> number of PUTs in progress
        self._locks = {}                # token -> {path, href, expires, owner}

    # ------------------------------------------------------------ paths

    def root(self):
        return os.path.realpath(self.root_fn())

    def split(self, urlpath):
        """'/cnc/a/b.nc' -> ['a', 'b.nc']. Raises DavError(404/403)."""
        path = urllib.parse.urlparse(urlpath).path
        if path != PREFIX and not path.startswith(PREFIX + "/"):
            raise DavError(404)
        parts = []
        for raw in path[len(PREFIX):].split("/"):
            if not raw:
                continue
            seg = urllib.parse.unquote(raw)
            if seg in (".", "..") or "/" in seg or "\\" in seg or "\0" in seg:
                raise DavError(403, "bad path")
            parts.append(seg)
        return parts

    def fs_path(self, parts):
        """Where those URL segments live: the job dir, or the side folder for dot files."""
        hidden = any(p.startswith(".") for p in parts)
        base = os.path.realpath(self.meta_dir) if hidden else self.root()
        p = os.path.join(base, *parts) if parts else base
        # symlinks must not lead out: check the deepest existing ancestor
        probe = p
        while not os.path.lexists(probe) and probe != base:
            probe = os.path.dirname(probe)
        real = os.path.realpath(probe)
        if real != base and not real.startswith(base + os.sep):
            raise DavError(403, "outside the share")
        return p

    def href(self, parts, is_dir):
        h = PREFIX + "/" + "/".join(urllib.parse.quote(p) for p in parts)
        return h + "/" if is_dir and parts else h

    def children(self, parts):
        """Names under a folder: real non-dot entries + everything in the dot-file mirror."""
        names = set()
        try:
            names.update(n for n in os.listdir(self.fs_path(parts)) if not n.startswith("."))
        except OSError:
            pass
        if not any(p.startswith(".") for p in parts):
            mirror = os.path.join(self.meta_dir, *parts) if parts else self.meta_dir
            try:
                names.update(n for n in os.listdir(mirror) if n.startswith("."))
            except OSError:
                pass
        return sorted(names)

    # ------------------------------------------------------------ busy

    def busy_paths(self):
        """Files not to be offered as loadable: being written or locked by the Mac."""
        now = self.clock()
        with self._lock:
            for tok in [t for t, lk in self._locks.items() if lk["expires"] < now]:
                del self._locks[tok]
            return {os.path.realpath(p) for p in self._writing} | \
                   {os.path.realpath(lk["path"]) for lk in self._locks.values()}

    def _begin(self, p):
        with self._lock:
            self._writing[p] = self._writing.get(p, 0) + 1

    def _end(self, p):
        with self._lock:
            n = self._writing.get(p, 1) - 1
            if n <= 0:
                self._writing.pop(p, None)
            else:
                self._writing[p] = n

    # ------------------------------------------------------------ properties

    def stat_props(self, parts, p):
        st = os.stat(p)
        is_dir = os.path.isdir(p)
        props = {
            "resourcetype": "<D:collection/>" if is_dir else "",
            "getlastmodified": _httpdate(st.st_mtime),
            "creationdate": _isodate(st.st_ctime),
            "displayname": escape(parts[-1] if parts else "cnc"),
            "getetag": '"%x-%x"' % (int(st.st_mtime * 1000), st.st_size),
            "supportedlock": ("<D:lockentry><D:lockscope><D:exclusive/></D:lockscope>"
                              "<D:locktype><D:write/></D:locktype></D:lockentry>"),
            "lockdiscovery": "",
        }
        if not is_dir:
            props["getcontentlength"] = str(st.st_size)
            props["getcontenttype"] = "text/plain" if p.lower().endswith(
                (".nc", ".gcode", ".ngc", ".tap", ".txt")) else "application/octet-stream"
        else:
            try:
                vfs = os.statvfs(p)
                free = vfs.f_bavail * vfs.f_frsize
                # Not advertised: macOS's WebDAV client hangs ~90 s in mount() when the server
                # answers quota-available-bytes (any value; found 2026-12-01 against a local
                # copy; Apache, which omits it, mounts instantly). Disk-full checks stay in put().
                props["quota-used-bytes"] = str((vfs.f_blocks - vfs.f_bfree) * vfs.f_frsize)
            except (OSError, AttributeError):
                pass
        return is_dir, props

    def propfind(self, urlpath, depth, body):
        """-> multistatus XML (bytes)."""
        parts = self.split(urlpath)
        p = self.fs_path(parts)
        if not os.path.exists(p):
            raise DavError(404)
        wanted = None                           # None = allprop
        if body and body.strip():
            try:
                doc = ET.fromstring(body)
            except ET.ParseError:
                raise DavError(400, "bad XML")
            prop = doc.find("{DAV:}prop")
            if prop is not None:
                wanted = [(c.tag[1:].split("}")[0] if c.tag.startswith("{") else "",
                           c.tag.split("}")[-1]) for c in prop]
        out = ['<?xml version="1.0" encoding="utf-8"?>\n<D:multistatus xmlns:D="DAV:">']
        targets = [parts]
        if depth != "0" and os.path.isdir(p):
            targets += [parts + [n] for n in self.children(parts)]
        for t in targets:
            try:
                is_dir, props = self.stat_props(t, self.fs_path(t))
            except (OSError, DavError):
                continue
            out.append(self._response(self.href(t, is_dir), props, wanted))
        out.append("</D:multistatus>")
        return "".join(out).encode("utf-8")

    @staticmethod
    def _response(href, props, wanted):
        ok, missing = [], []
        if wanted is None:
            ok = [("<D:%s>%s</D:%s>" % (k, v, k)) if v else "<D:%s/>" % k for k, v in props.items()]
        else:
            for ns, name in wanted:
                if ns == DAV and name in props:
                    v = props[name]
                    ok.append(("<D:%s>%s</D:%s>" % (name, v, name)) if v else "<D:%s/>" % name)
                elif ns == DAV:
                    missing.append("<D:%s/>" % name)
                else:
                    missing.append('<x:%s xmlns:x="%s"/>' % (name, escape(ns, {'"': "&quot;"})))
        s = "<D:response><D:href>%s</D:href>" % escape(href)
        if ok:
            s += ("<D:propstat><D:prop>%s</D:prop><D:status>HTTP/1.1 200 OK</D:status>"
                  "</D:propstat>" % "".join(ok))
        if missing:
            s += ("<D:propstat><D:prop>%s</D:prop><D:status>HTTP/1.1 404 Not Found</D:status>"
                  "</D:propstat>" % "".join(missing))
        return s + "</D:response>"

    def proppatch(self, urlpath, body):
        """Finder sets its own properties; we keep none but say yes so it carries on."""
        parts = self.split(urlpath)
        p = self.fs_path(parts)
        if not os.path.exists(p):
            raise DavError(404)
        names = []
        try:
            doc = ET.fromstring(body or b"<x/>")
            for prop in doc.iter("{DAV:}prop"):
                names += [c.tag for c in prop]
        except ET.ParseError:
            raise DavError(400, "bad XML")
        props = "".join('<x:%s xmlns:x="%s"/>' % (t.split("}")[-1],
                                                    escape(t[1:].split("}")[0], {'"': "&quot;"}))
                        if t.startswith("{") else "<%s/>" % t for t in names)
        return ('<?xml version="1.0" encoding="utf-8"?>\n<D:multistatus xmlns:D="DAV:">'
                "<D:response><D:href>%s</D:href><D:propstat><D:prop>%s</D:prop>"
                "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
                % (escape(self.href(parts, os.path.isdir(p))), props)).encode("utf-8")

    # ------------------------------------------------------------ files

    def open_read(self, urlpath):
        """-> (path, size, mtime) of a file, or raises."""
        p = self.fs_path(self.split(urlpath))
        if not os.path.isfile(p):
            raise DavError(404)
        st = os.stat(p)
        return p, st.st_size, st.st_mtime

    def free_bytes(self, p):
        try:
            vfs = os.statvfs(p)
            return vfs.f_bavail * vfs.f_frsize - self.reserve
        except (OSError, AttributeError):
            return 1 << 62

    def put(self, urlpath, chunks, expected=None):
        """Write the body (iterable of bytes) atomically. Returns 201 (new) or 204 (replaced)."""
        parts = self.split(urlpath)
        if not parts:
            raise DavError(405)
        p = self.fs_path(parts)
        folder = os.path.dirname(p)
        if os.path.isdir(p):
            raise DavError(405, "is a folder")
        hidden = parts[-1].startswith(".") or any(x.startswith(".") for x in parts[:-1])
        if hidden:
            os.makedirs(folder, exist_ok=True)       # mirror folders appear as needed
        elif not os.path.isdir(folder):
            raise DavError(409, "no such folder")
        if expected is not None and expected > self.free_bytes(folder):
            raise DavError(507, "not enough space on the touchscreen's SD card")
        existed = os.path.exists(p)
        tmp = os.path.join(folder, "." + parts[-1] + PART)
        self._begin(p)
        try:
            n = 0
            with open(tmp, "wb") as f:
                for data in chunks:
                    f.write(data)
                    n += len(data)
                    if n % (16 << 20) < len(data) and self.free_bytes(folder) < 0:
                        raise DavError(507, "not enough space on the touchscreen's SD card")
            os.replace(tmp, p)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        finally:
            self._end(p)
        return 204 if existed else 201

    def mkcol(self, urlpath):
        parts = self.split(urlpath)
        p = self.fs_path(parts)
        if os.path.exists(p):
            raise DavError(405, "exists")
        if any(x.startswith(".") for x in parts):
            os.makedirs(p, exist_ok=True)
            return 201
        if not os.path.isdir(os.path.dirname(p)):
            raise DavError(409)
        os.mkdir(p)
        return 201

    def _mirror(self, parts):
        return os.path.join(self.meta_dir, *parts)

    def _remove(self, parts, p, to_trash=True):
        hidden = any(x.startswith(".") for x in parts)
        if not hidden and to_trash and self.trash_put is not None:
            self.trash_put(p)
        elif os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        else:
            os.remove(p)
        if not hidden:                              # Finder's ._ files etc. under that folder
            m = self._mirror(parts)
            if os.path.isdir(m):
                shutil.rmtree(m, ignore_errors=True)

    def delete(self, urlpath):
        parts = self.split(urlpath)
        if not parts:
            raise DavError(403, "can't delete the share")
        p = self.fs_path(parts)
        if not os.path.lexists(p):
            raise DavError(404)
        self._remove(parts, p)
        self._drop_locks(p)
        return 204

    def move_copy(self, urlpath, dest, overwrite=True, move=True):
        src_parts = self.split(urlpath)
        dst_parts = self.split(dest)
        if not src_parts or not dst_parts:
            raise DavError(403)
        src, dst = self.fs_path(src_parts), self.fs_path(dst_parts)
        if not os.path.lexists(src):
            raise DavError(404)
        if src == dst:
            raise DavError(403, "same place")
        if os.path.isdir(src) and (dst + os.sep).startswith(src + os.sep):
            raise DavError(409, "into itself")
        folder = os.path.dirname(dst)
        if any(x.startswith(".") for x in dst_parts):
            os.makedirs(folder, exist_ok=True)
        elif not os.path.isdir(folder):
            raise DavError(409)
        existed = os.path.lexists(dst)
        if existed:
            if not overwrite:
                raise DavError(412, "exists")
            # what Finder replaces goes to the trash too
            self._remove(dst_parts, dst)
        if move:
            shutil.move(src, dst)
            m = self._mirror(src_parts)
            if os.path.isdir(m) and not any(x.startswith(".") for x in src_parts):
                os.makedirs(os.path.dirname(self._mirror(dst_parts)), exist_ok=True)
                shutil.move(m, self._mirror(dst_parts))
            self._drop_locks(src)
        elif os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return 204 if existed else 201

    # ------------------------------------------------------------ locks

    def _drop_locks(self, p):
        with self._lock:
            for tok in [t for t, lk in self._locks.items()
                        if lk["path"] == p or lk["path"].startswith(p + os.sep)]:
                del self._locks[tok]

    def lock(self, urlpath, body, token=None, timeout=LOCK_SECONDS):
        """New lock (body) or refresh (token). Returns (status, token, xml bytes)."""
        parts = self.split(urlpath)
        p = self.fs_path(parts)
        status = 200
        now = self.clock()
        with self._lock:
            lk = self._locks.get(token) if token else None
        if lk is None:
            if not (body and body.strip()):
                raise DavError(412, "no such lock")
            owner = ""
            try:
                doc = ET.fromstring(body)
                o = doc.find("{DAV:}owner")
                if o is not None:
                    h = o.find("{DAV:}href")
                    owner = (h.text if h is not None else o.text) or ""
            except ET.ParseError:
                raise DavError(400, "bad XML")
            if not os.path.exists(p):           # lock on a new name creates an empty file
                if parts and parts[-1].startswith(".") or any(x.startswith(".") for x in parts):
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                elif not os.path.isdir(os.path.dirname(p)):
                    raise DavError(409)
                open(p, "ab").close()
                status = 201
            token = "opaquelocktoken:%s" % uuid.uuid4()
            lk = {"path": p, "href": self.href(parts, os.path.isdir(p)), "owner": owner}
        lk["expires"] = now + timeout
        with self._lock:
            self._locks[token] = lk
        owner = ("<D:owner><D:href>%s</D:href></D:owner>" % escape(lk["owner"])
                 if lk["owner"] else "")
        xml = ('<?xml version="1.0" encoding="utf-8"?>\n<D:prop xmlns:D="DAV:"><D:lockdiscovery>'
               "<D:activelock><D:locktype><D:write/></D:locktype><D:lockscope><D:exclusive/>"
               "</D:lockscope><D:depth>0</D:depth>%s<D:timeout>Second-%d</D:timeout>"
               "<D:locktoken><D:href>%s</D:href></D:locktoken><D:lockroot><D:href>%s</D:href>"
               "</D:lockroot></D:activelock></D:lockdiscovery></D:prop>"
               % (owner, timeout, token, escape(lk["href"])))
        return status, token, xml.encode("utf-8")

    def unlock(self, token):
        with self._lock:
            self._locks.pop(token, None)
        return 204


# ---------------------------------------------------------------- HTTP side

def read_chunks(rfile, headers, block=65536):
    """The request body as bytes pieces: Content-Length or chunked transfer encoding."""
    if "chunked" in (headers.get("Transfer-Encoding") or "").lower():
        while True:
            line = rfile.readline(1024)
            if not line:
                raise DavError(400, "body cut short")
            try:
                size = int(line.split(b";")[0].strip(), 16)
            except ValueError:
                raise DavError(400, "bad chunk")
            if size == 0:
                while rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                    pass
                return
            while size:
                data = rfile.read(min(block, size))
                if not data:
                    raise DavError(400, "body cut short")
                size -= len(data)
                yield data
            rfile.readline(1024)
    else:
        try:
            n = int(headers.get("Content-Length") or 0)
        except ValueError:
            raise DavError(400, "bad length")
        while n > 0:
            data = rfile.read(min(block, n))
            if not data:
                raise DavError(400, "body cut short")
            n -= len(data)
            yield data


def read_small(rfile, headers):
    out, n = [], 0
    for data in read_chunks(rfile, headers):
        n += len(data)
        if n > MAX_XML:
            raise DavError(413, "too big")
        out.append(data)
    return b"".join(out)


def _range(header, size):
    """'bytes=a-b' -> (start, end) inclusive, or None for the whole file."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    a, _, b = header[6:].partition("-")
    try:
        if a == "":
            start, end = max(0, size - int(b)), size - 1
        else:
            start, end = int(a), (int(b) if b else size - 1)
    except ValueError:
        return None
    if start > end or start >= size:
        return None
    return start, min(end, size - 1)


def handle(h, share):
    """Serve one WebDAV request on BaseHTTPRequestHandler `h` (HTTP/1.1)."""
    m = h.command
    body_read = False               # an error before the body is read closes the connection

    def send(code, data=b"", ctype="application/xml; charset=utf-8", extra=()):
        h.send_response(code)
        for k, v in extra:
            h.send_header(k, v)
        if data or code not in (204, 304):
            h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(data)))
        if h.close_connection:
            h.send_header("Connection", "close")
        h.end_headers()
        if data and m != "HEAD":
            h.wfile.write(data)

    try:
        if share is None:
            raise DavError(404, "The job-files share is off (Setup > Network on the touchscreen).")
        if m in ("DELETE", "UNLOCK", "MOVE", "COPY", "GET", "HEAD", "OPTIONS"):
            # these have no body we use; read it so the connection stays in step (small only)
            read_small(h.rfile, h.headers)
            body_read = True
        if m == "OPTIONS":
            send(200, extra=(("DAV", "1, 2"), ("MS-Author-Via", "DAV"),
                             ("Allow", "OPTIONS, PROPFIND, PROPPATCH, GET, HEAD, PUT, DELETE, "
                                       "MKCOL, MOVE, COPY, LOCK, UNLOCK")))
        elif m == "PROPFIND":
            body = read_small(h.rfile, h.headers)
            body_read = True
            depth = (h.headers.get("Depth") or "1").strip()
            send(207, share.propfind(h.path, depth, body))
        elif m == "PROPPATCH":
            body = read_small(h.rfile, h.headers)
            body_read = True
            send(207, share.proppatch(h.path, body))
        elif m in ("GET", "HEAD"):
            parts = share.split(h.path)
            p = share.fs_path(parts)
            if os.path.isdir(p):
                names = share.children(parts)
                send(200, ("\n".join(names) + "\n").encode(), "text/plain; charset=utf-8")
                return
            path, size, mtime = share.open_read(h.path)
            rng = _range(h.headers.get("Range"), size)
            start, end = rng if rng else (0, size - 1)
            h.send_response(206 if rng else 200)
            h.send_header("Content-Type", "application/octet-stream")
            h.send_header("Content-Length", str(max(0, end - start + 1)))
            h.send_header("Last-Modified", _httpdate(mtime))
            h.send_header("Accept-Ranges", "bytes")
            if rng:
                h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            h.end_headers()
            if m == "GET" and size:
                with open(path, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        data = f.read(min(65536, left))
                        if not data:
                            break
                        h.wfile.write(data)
                        left -= len(data)
        elif m == "PUT":
            exp = h.headers.get("X-Expected-Entity-Length") or h.headers.get("Content-Length")
            try:
                exp = int(exp) if exp else None
            except ValueError:
                exp = None
            code = share.put(h.path, read_chunks(h.rfile, h.headers), exp)
            body_read = True
            send(code)
        elif m == "MKCOL":
            if read_small(h.rfile, h.headers):
                body_read = True
                raise DavError(415)
            body_read = True
            send(share.mkcol(h.path))
        elif m == "DELETE":
            send(share.delete(h.path))
        elif m in ("MOVE", "COPY"):
            dest = h.headers.get("Destination")
            if not dest:
                raise DavError(400, "no Destination")
            over = (h.headers.get("Overwrite") or "T").strip().upper() != "F"
            send(share.move_copy(h.path, dest, over, move=(m == "MOVE")))
        elif m == "LOCK":
            body = read_small(h.rfile, h.headers)
            body_read = True
            token = None
            hdr = h.headers.get("If") or ""
            if "opaquelocktoken:" in hdr:
                token = hdr[hdr.index("opaquelocktoken:"):].split(">")[0]
            secs = LOCK_SECONDS
            t = (h.headers.get("Timeout") or "").split(",")[0].strip()
            if t.lower().startswith("second-"):
                try:
                    secs = max(60, min(3600, int(t[7:])))
                except ValueError:
                    pass
            code, token, xml = share.lock(h.path, body, token, secs)
            send(code, xml, extra=(("Lock-Token", "<%s>" % token),))
        elif m == "UNLOCK":
            tok = (h.headers.get("Lock-Token") or "").strip().strip("<>")
            send(share.unlock(tok))
        else:
            raise DavError(405)
    except DavError as e:
        if not body_read:
            h.close_connection = True
        send(e.code, (str(e) + "\n").encode() if str(e) != str(e.code) else b"",
             "text/plain; charset=utf-8")
    except OSError as e:
        if not body_read:
            h.close_connection = True
        send(507 if getattr(e, "errno", None) == 28 else 500, (str(e) + "\n").encode(),
             "text/plain; charset=utf-8")


DAV_METHODS = ("OPTIONS", "PROPFIND", "PROPPATCH", "MKCOL", "MOVE", "COPY", "LOCK", "UNLOCK",
               "DELETE")
