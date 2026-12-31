"""Updating from GitHub, with a small web server in its place and a pretend installer."""

import base64
import hashlib
import io
import json
import tarfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from web.deploy import update

OLD, NEW = "5.18-20260101000000-aaaaaaaaaa", "5.18-20260202000000-bbbbbbbbbb"
KEY = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def site(tmp_path):
    (tmp_path / "github").mkdir()
    (tmp_path / "opt" / "releases" / OLD).mkdir(parents=True)
    (tmp_path / "opt" / "current").symlink_to(tmp_path / "opt" / "releases" / OLD)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path / "github")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def publish(folder, version=NEW, script='echo "$@" >>"$(dirname "$0")/../installed"', key=KEY, **changed):
    file, packed = f"gncweb-{version}-debian13-amd64.tar.gz", io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        entry = tarfile.TarInfo(f"gncweb-{version}/web/deploy/install_release.sh")
        entry.size = len(script)
        archive.addfile(entry, io.BytesIO(script.encode()))
    (folder / file).write_bytes(packed.getvalue())
    about = {"version": version, "file": file, "sha256": hashlib.sha256(packed.getvalue()).hexdigest()} | changed
    (folder / "release.json").write_text(json.dumps(about))
    (folder / "release.json.sig").write_bytes(base64.b64encode(key.sign((folder / "release.json").read_bytes())))
    return folder / file


def run(site, busy=False, **extra):
    return update.update(site[0] / "opt", site[1], PUBLIC, busy=lambda name: busy, **extra)


def installed(site):
    log = site[0] / "opt" / "installed"
    return log.read_text().splitlines() if log.exists() else []


def test_installs_a_newer_signed_release_and_cleans_up(site):
    publish(site[0] / "github")
    assert run(site) == f"Updated to {NEW}."
    assert len(installed(site)) == 1 and installed(site)[0].startswith("--name opt ") and NEW in installed(site)[0]
    assert not list((site[0] / "opt").glob("update-*"))


@pytest.mark.parametrize("version", [OLD, "5.18-20251231000000-cccccccccc", "5.9-20260301000000-cccccccccc"])
def test_never_goes_back(site, version):
    publish(site[0] / "github", version)
    assert "newest" in run(site) and "newest" in run(site, now=True)
    assert installed(site) == []


def test_refuses_what_we_did_not_sign(site):
    folder = site[0] / "github"
    publish(folder, key=Ed25519PrivateKey.generate())
    with pytest.raises(update.Refused, match="not signed"):
        run(site, now=True)
    file = publish(folder)
    (folder / "release.json").write_text((folder / "release.json").read_text().replace("5.18", "5.19"))
    with pytest.raises(update.Refused, match="not signed"):
        run(site)
    publish(folder)
    file.write_bytes(file.read_bytes() + b"x")
    with pytest.raises(update.Refused, match="not the one that was signed"):
        run(site)
    for name in ("../../etc/passwd", f"gncweb-{OLD}-debian13-amd64.tar.gz"):
        publish(folder, file=name)
        with pytest.raises(update.Refused, match="does not belong"):
            run(site)
    assert installed(site) == []


def test_waits_while_somebody_is_working(site):
    publish(site[0] / "github")
    assert "waiting" in run(site, busy=True) and installed(site) == []
    (site[0] / "opt" / "upgrade-in-progress").touch()
    assert "Updated" in run(site, busy=True)


def test_a_failed_release_is_not_tried_every_night(site):
    publish(site[0] / "github", script="exit 1")
    with pytest.raises(update.Refused, match="was not installed"):
        run(site)
    publish(site[0] / "github")
    assert "did not work" in run(site) and installed(site) == []
    assert "Updated" in run(site, now=True)
    publish(site[0] / "github")
    assert "Updated" in run(site)


def test_off_until_it_is_set_up(monkeypatch, capsys):
    monkeypatch.delenv("GNCWEB_UPDATE_REPO", raising=False)
    assert update.main() == 0 and "off" in capsys.readouterr().out
    monkeypatch.setenv("GNCWEB_UPDATE_KEY", PUBLIC)
    monkeypatch.setenv("GNCWEB_UPDATE_REPO", "https://elsewhere.example/x")
    assert update.main() == 1
