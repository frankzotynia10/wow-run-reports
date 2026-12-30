"""Finds a newer release on GitHub, downloads its installer and checks it. Nothing about this computer is sent."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

from . import __version__

REPO = "frankzotynia10/wow-run-reports"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
AGENT = {"User-Agent": "wow-run-reports"}
MAX_SIZE = 300_000_000


class UpdateError(Exception):
    """Safe to print."""


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise urllib.error.URLError("redirect to an address without https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    return urllib.request.build_opener(_HttpsOnly).open(urllib.request.Request(url, headers=AGENT), timeout=30)


def number(version):
    """1.2.3 as something that can be compared, or None. Test versions such as 1.2.3-rc1 do not count."""
    return tuple(map(int, version.split("."))) if re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", version) else None


def installer_name(version): return f"WoW-run-reports-setup-{version}.exe"


def newer(open_url=_open):
    """The version number of a newer release, or "". Raises UpdateError if GitHub gives no usable answer."""
    failure = None
    try:
        with open_url(LATEST) as answer:
            release = json.loads(answer.read(2_000_000))
        version = str(release["tag_name"]).removeprefix("v")
        names = {a["name"] for a in release["assets"]}
        if number(version) and number(version) > number(__version__):
            if {installer_name(version), installer_name(version) + ".sha256"} <= names:
                return version
            failure = "the new release has no installer yet"
    except urllib.error.HTTPError as e:
        if e.code == 404:    # nothing was ever released
            return ""
        failure = "GitHub is limiting requests, try again later" if e.code in (403, 429) else f"GitHub answered with error {e.code}"
    except Exception as e:
        failure = f"could not get a valid response from GitHub ({type(e).__name__})"
    if failure:
        raise UpdateError(failure)
    return ""


def download(version, folder, open_url=_open):
    """Returns the path of the checked installer. A file that fails the check is deleted."""
    clear(folder)
    os.makedirs(folder, exist_ok=True)
    name = installer_name(version)
    url, path = f"{DOWNLOADS}v{version}/{name}", os.path.join(folder, name)
    digest, size = hashlib.sha256(), 0
    try:
        with open_url(url + ".sha256") as answer:
            wanted = re.match(r"([0-9a-fA-F]{64})(\s|$)", answer.read(1000).decode("ascii", "replace"))
        if not wanted:
            raise UpdateError("the release is missing its checksum")
        with open_url(url) as answer, open(path + ".part", "wb") as f:
            while block := answer.read(1 << 20):
                size += len(block)
                if size > MAX_SIZE:
                    raise UpdateError("the download is larger than expected")
                digest.update(block)
                f.write(block)
        if digest.hexdigest() != wanted[1].lower():
            raise UpdateError("the download is damaged (checksum mismatch)")
        os.replace(path + ".part", path)
    except UpdateError:
        clear(folder)
        raise
    except Exception as e:
        clear(folder)
        raise UpdateError(f"the installer could not be downloaded ({type(e).__name__})") from None
    return path


def clear(folder): shutil.rmtree(folder, ignore_errors=True)


def start(path):
    """Runs the installer without questions. It stops this program, replaces it and starts it again."""
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS if sys.platform == "win32" else 0
    try:
        return subprocess.Popen([path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"],
                                cwd=os.path.dirname(path), creationflags=flags)
    except OSError as e:
        raise UpdateError(f"the installer could not be started ({type(e).__name__})") from None
