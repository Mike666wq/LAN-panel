"""Run both modes of a local image and check the published loopback HTTP endpoint."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4


@contextmanager
def running(docker, image, platform, demo, *, extra_env=None, volume=None):
    name = f"lan-smoke-{uuid4().hex[:12]}"
    environment = ["--env", "LAN_DEMO=1"] if demo else []
    for k, v in (extra_env or {}).items():
        environment.extend(["--env", f"{k}={v}"])
    mounts = ["--volume", f"{volume}:/data"] if volume else []
    container = docker("run", "--detach", "--pull=never", "--platform", platform,
                       "--name", name, "--publish", "127.0.0.1::8080",
                       "--cap-drop=ALL", "--security-opt=no-new-privileges",
                       *mounts, *environment, image)
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            health = docker("inspect", "--format", "{{.State.Health.Status}}", container)
            if health == "healthy":
                break
            if health == "unhealthy":
                raise RuntimeError(f"{name} is unhealthy")
            time.sleep(1)
        else:
            raise RuntimeError(f"{name} never became healthy")
        address, port = docker("port", container, "8080/tcp").rsplit(":", 1)
        assert address == "127.0.0.1", address
        docker("exec", container, "python", "-c", "\n".join((
            "from pathlib import Path",
            "import os, platform, sys",
            "assert sys.version_info[:2] == (3, 12)",
            f"assert platform.machine() == {dict(amd64='x86_64', arm64='aarch64')[platform.split('/')[-1]]!r}",
            "assert os.getuid() == os.getgid() == 10001",
            "assert not any(Path('/app', name).exists() for name in ('tests', 'models', '.git', '.env'))",
            "file = Path('/data/.probe')",
            "assert file.write_text('ok') == 2 and file.read_text() == 'ok'",
            "file.unlink()",
        )))
        yield int(port)
    except BaseException:
        subprocess.run(docker.command + ["logs", container], check=False)
        raise
    finally:
        docker("rm", "--force", "--volumes", container)


class Docker:
    def __init__(self, host):
        self.command = ["docker", "--host", host] if host else ["docker"]

    def __call__(self, *args):
        return subprocess.check_output(self.command + list(args), text=True).strip()


def request(port, method, target, *, headers=None, body=None, content_type=None, status=200):
    conn = HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, target, body=body, headers=headers or {})
        response = conn.getresponse()
        data = response.read()
        assert response.status == status, (method, target, response.status, data)
        if content_type is not None:
            assert response.getheader("Content-Type") == content_type, target
        assert int(response.getheader("Content-Length")) == len(data), target
        assert response.getheader("X-Content-Type-Options") == "nosniff", target
        if (content_type or "").startswith("application/json"):
            assert response.getheader("Cache-Control") == "no-store", target
        return data
    finally:
        conn.close()


def get(port, target, content_type, status=200):
    return request(port, "GET", target, content_type=content_type, status=status)


def check_image(docker, image, platform):
    json_type = "application/json; charset=utf-8"
    with running(docker, image, platform, demo=False) as port:
        assert json.loads(get(port, "/healthz", json_type)) == {"status": "ok"}
        live = json.loads(get(port, "/api/overview", json_type))
        assert (live["mode"], live["scenario"]) == ("live", None)
        assert all(live[field] == [] for field in ("devices", "links", "paths", "networkPaths", "events"))
        assert live["networkSummary"]["counts"]["totalDevices"] == 0
        assert "error" in json.loads(get(port, "/api/overview?scenario=normal", json_type, 400))
        for target in ("/.git/config", "/docs", "/api/overview/", "/assets/%2e%2e/index.html",
                       "/assets/models/Manifest.json"):
            assert "error" in json.loads(get(port, target, json_type, 404)), target
        assert b"<html" in get(port, "/", "text/html; charset=utf-8")
        for stylesheet in ("styles.css", "flow-icons.css", "linux-ssh.css", "network-relations.css"):
            assert get(port, f"/{stylesheet}", "text/css; charset=utf-8"), stylesheet
        flow_icons = Path(__file__).resolve().parents[2] / "web" / "assets" / "icons" / "flow-ui"
        expected = json.loads((flow_icons / "manifest.json").read_text(encoding="utf-8"))["ready"]
        assert {f.stem for f in flow_icons.glob("*.png")} == set(expected)
        for key in expected:
            asset = get(port, f"/assets/icons/flow-ui/{key}.png", "image/png")
            assert asset == (flow_icons / f"{key}.png").read_bytes(), key
        for target in ("/js/app.js", "/vendor/three/three.module.js", "/vendor/three/loaders/GLTFLoader.js"):
            assert get(port, target, "text/javascript; charset=utf-8"), target
        assert json.loads(get(port, "/assets/manifest.json", json_type))
        manifest = json.loads(get(port, "/assets/models/manifest.json", json_type))
        assert manifest["glbs"] and manifest["pngs"]
        for key in manifest["glbs"]:
            asset = get(port, f"/assets/models/{key}.glb", "model/gltf-binary")
            assert asset[:4] == b"glTF" and int.from_bytes(asset[8:12], "little") == len(asset), key
        for key in manifest["pngs"]:
            assert get(port, f"/assets/models/{key}.png", "image/png").startswith(b"\x89PNG\r\n\x1a\n"), key
    with running(docker, image, platform, demo=True) as port:
        for query, scenario in (("", "dns"), ("?scenario=normal", "normal"), ("?scenario=remote", "remote"),
                                ("?scenario=stale", "stale")):
            demo = json.loads(get(port, "/api/overview" + query, json_type))
            assert (demo["mode"], demo["scenario"]) == ("demo", scenario)
            assert demo["capabilities"] == {"inventoryWrite": False, "reportImport": False, "sshCollect": False}
            assert demo["devices"], scenario
            assert demo["networkPaths"] and demo["networkSummary"]["counts"]["totalRelations"] > 0, scenario
        rel_demo = json.loads(get(port, "/api/network-relations?scenario=dns", json_type))
        assert (rel_demo["mode"], rel_demo["scenario"]) == ("demo", "dns")
        assert rel_demo["relations"] and rel_demo["paths"]
    # 同卷重启持久化与鉴权实测（临时命名卷，测试后清理）。
    volume_name = f"lan-smoke-vol-{uuid4().hex[:12]}"
    smoke_token = f"smoke-token-{uuid4().hex}"
    auth_headers = {"Authorization": f"Bearer {smoke_token}"}
    docker("volume", "create", volume_name)
    try:
        env = {"LAN_DATA_DIR": "/data", "LAN_ADMIN_TOKEN": smoke_token}
        with running(docker, image, platform, demo=False, extra_env=env, volume=volume_name) as port:
            assert json.loads(get(port, "/healthz", json_type)) == {"status": "ok"}
            request(port, "GET", "/api/overview", content_type=json_type, status=401)
            ov = json.loads(request(port, "GET", "/api/overview", headers=auth_headers, content_type=json_type))
            assert ov["capabilities"] == {"inventoryWrite": True, "reportImport": True, "sshCollect": False}
            assert ov["devices"] == []
            created = json.loads(request(
                port, "POST", "/api/devices",
                headers={**auth_headers, "Content-Type": "application/json"},
                body=json.dumps({"id": "dev-vol", "name": "卷持久化测试", "addresses": ["192.0.2.55"]}).encode(),
                content_type=json_type, status=201,
            ))
            assert created["device"]["revision"] == 1
        with running(docker, image, platform, demo=False, extra_env={"LAN_DATA_DIR": "/data"}, volume=volume_name) as port:
            # 生产重启漏配令牌回归：不泄露同卷旧清单、历史或报告，也不清库。
            assert json.loads(get(port, "/healthz", json_type)) == {"status": "ok"}
            ov_nt = json.loads(get(port, "/api/overview", json_type))
            assert (ov_nt["mode"], ov_nt["devices"], ov_nt["events"]) == ("live", [], [])
            assert ov_nt["capabilities"] == {"inventoryWrite": False, "reportImport": False, "sshCollect": False}
            for target in ("/api/devices", "/api/devices/dev-vol",
                           "/api/devices/dev-vol/history", "/api/devices/dev-vol/reports"):
                request(port, "GET", target, content_type=json_type, status=403)
            request(port, "POST", "/api/devices",
                    headers={"Content-Type": "application/json"},
                    body=json.dumps({"name": "no-token"}).encode(),
                    content_type=json_type, status=403)
        with running(docker, image, platform, demo=False, extra_env=env, volume=volume_name) as port:
            assert json.loads(get(port, "/healthz", json_type)) == {"status": "ok"}
            ov2 = json.loads(request(port, "GET", "/api/overview", headers=auth_headers, content_type=json_type))
            assert [d["id"] for d in ov2["devices"]] == ["dev-vol"]
            assert ov2["devices"][0]["addresses"] == ["192.0.2.55"]
            detail = json.loads(request(port, "GET", "/api/devices/dev-vol", headers=auth_headers, content_type=json_type))
            assert detail["device"]["id"] == "dev-vol"
            assert detail["history"]
    finally:
        docker("volume", "rm", "--force", volume_name)
    print(f"{platform}: healthy, non-root, writable /data, live/demo API, static assets, missing-token isolation, and volume persistence passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docker-host")
    parser.add_argument("--platform", choices=("linux/amd64", "linux/arm64"), required=True)
    parser.add_argument("image")
    options = parser.parse_args()
    check_image(Docker(options.docker_host), options.image, options.platform)
