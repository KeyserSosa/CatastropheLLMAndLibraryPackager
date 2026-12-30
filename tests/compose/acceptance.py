"""Opt-in checks against a provisioned local Compose project. See TESTING.md."""
import argparse
import http.client
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {"panel": 8899, "webui": 8080, "kiwix": 8090}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def check_status(status, ports, books, external):
    for key in ("provider", "chat", "embedding", "assistant", "library"):
        require(status.get(key) is True, f"Panel not ready: {key}")
    require(status.get("external") is external, "Wrong provider mode")
    require(status.get("selected"), "No chat model selected")
    for key in ("files", "served"):
        require(status.get(key) == books, f"Expected {books} books: {key}")
    for key, service in (("chat_url", "webui"), ("library_url", "kiwix")):
        require(status.get(key) == f"http://localhost:{ports[service]}", f"Wrong {key}")


def check_ports(service, bindings, ports, offline):
    actual = {key: value for key, value in (bindings or {}).items() if value}
    if offline and not actual:
        return  # Some engines suppress publication; still require loopback HTTP below.
    expected = {}
    if service in TARGETS:
        expected[f"{TARGETS[service]}/tcp"] = [
            {"HostIp": "127.0.0.1", "HostPort": str(ports[service])}]
    require(actual == expected, f"Unexpected port bindings: {service}")


def docker(*args):
    return subprocess.check_output(["docker", *args], cwd=ROOT, text=True, timeout=30).strip()


def check_project(external, offline):
    compose = ["compose", "-f", "compose.yaml"]
    if external:
        compose.extend(["-f", "compose.external.yaml"])
    if offline:
        compose.extend(["-f", "tests/compose/offline.yaml"])
    services = json.loads(docker(*compose, "config", "--format", "json"))["services"]
    ports = {name: int(services[name]["ports"][0]["published"]) for name in TARGETS}
    expected = set(TARGETS) | {"gateway" if external else "ollama"}
    seen = set()
    for cid in docker(*compose, "ps", "-q", "--orphans").splitlines():
        name = docker("inspect", "--format",
                      '{{index .Config.Labels "com.docker.compose.service"}}', cid)
        require(name in expected - seen, "Unexpected or duplicate service")
        seen.add(name)
        bindings = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Ports}}", cid))
        check_ports(name, bindings, ports, offline)
        if offline:
            networks = json.loads(docker("inspect", "--format",
                                         "{{json .NetworkSettings.Networks}}", cid))
            require(len(networks) == 1, f"Expected one network: {name}")
            network = next(iter(networks.values()))["NetworkID"]
            internal = docker("network", "inspect", "--format", "{{.Internal}}", network)
            require(internal == "true", f"Non-internal network: {name}")
    require(seen == expected, "Missing running services: " + ", ".join(sorted(expected - seen)))
    return ports


def get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request("GET", path)
        with conn.getresponse() as response:
            require(response.status == 200, f"{port}{path}: HTTP {response.status}")
            return response.read()
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--books", type=int, required=True, help="expected complete ZIM count")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--external", action="store_true")
    mode.add_argument("--offline", action="store_true", help="require internal Docker networks")
    args = parser.parse_args()
    require(args.books > 0, "Expect at least one book")
    ports = check_project(args.external, args.offline)
    status = json.loads(get(ports["panel"], "/api/status"))
    check_status(status, ports, args.books, args.external)
    require(json.loads(get(ports["webui"], "/health")).get("status") is True, "WebUI unhealthy")
    feed = ET.fromstring(get(ports["kiwix"], "/catalog/v2/entries?count=-1"))
    require(len(feed.findall(".//{*}entry")) == args.books, "Wrong public catalog count")
    print(f"Ready: {args.books} books; service, Docker binding and loopback checks passed.")
    if args.offline:
        print("Internal networks confirmed; verify actual outbound denial separately.")


if __name__ == "__main__":
    main()
