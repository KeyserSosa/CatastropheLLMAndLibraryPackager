"""Deployment settings, provider inventory and explicit managed provisioning."""
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from . import ollama, paths


def enabled():
    return os.environ.get("LOCALLLM_COMPOSE") == "1"


def external():
    return enabled() and os.environ.get("OLLAMA_EXTERNAL") == "1"


def _origin(key, default):
    value = os.environ.get(key, default)
    if not re.fullmatch(r"https?://(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/?", value):
        raise ValueError(f"Invalid {key} origin")
    try:
        if urlsplit(value).port == 0:
            raise ValueError
    except ValueError:
        raise ValueError(f"Invalid {key} origin") from None
    return value.removesuffix("/")


def provider_url():
    return _origin("OLLAMA_URL", "" if external() else "http://ollama:11434")


def webui_url():
    return _origin("WEBUI_URL", "http://webui:8080")


def library_url():
    return _origin("KIWIX_URL", "http://kiwix:8090")


def public_library_url():
    return f"http://localhost:{paths.LIBRARY_PORT}"


def validate_model(name):
    component = r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*"
    if (not isinstance(name, str) or len(name) > 255
            or not re.fullmatch(rf"(?:{component}/){{0,2}}{component}(?::{component})?", name)
            or name.lower().split(":")[0] == "nomic-embed-text"):
        raise ValueError("Select a valid local chat model tag")
    return name


def selected_model():
    try:
        return validate_model((Path(paths.STATE) / "chat-model").read_text(encoding="ascii"))
    except FileNotFoundError:
        return None


def select_model(name):
    validate_model(name)
    paths.ensure_dirs(paths.STATE)
    with tempfile.NamedTemporaryFile(dir=paths.STATE, mode="w", delete=False) as f:
        f.write(name)
    os.replace(f.name, Path(paths.STATE) / "chat-model")


def _connection(url, timeout):
    origin = urlsplit(url)
    connection = http.client.HTTPSConnection if origin.scheme == "https" else http.client.HTTPConnection
    return connection(origin.hostname, origin.port, timeout=timeout)


def _inventory():
    conn = _connection(provider_url(), 5)
    try:
        conn.request("GET", "/api/tags")
        with conn.getresponse() as response:
            if response.status != 200:
                raise ollama.ExternalError(f"Ollama inventory: HTTP {response.status}")
            return json.load(response)
    except (OSError, http.client.HTTPException, ValueError):
        raise ollama.ExternalError("Cannot read Ollama inventory") from None
    finally:
        conn.close()


def provider_tags():
    data = _inventory()
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list) or not all(isinstance(m, dict) and isinstance(m.get("name"), str)
                                               and m["name"].strip() for m in models):
        raise ollama.ExternalError("Invalid Ollama inventory")
    return {m["name"] for m in models}


def check_models(name):
    ollama.validate_tags(validate_model(name), _inventory())


def pull_missing(name):
    if not enabled() or external():
        raise ValueError("Managed Ollama required")
    for tag in (validate_model(name), "nomic-embed-text"):
        if ollama.has_tag(tag, provider_tags()):
            print(f"Already installed: {tag}")
            continue
        print(f"Downloading {tag}")
        conn = _connection(provider_url(), 300)
        try:
            conn.request("POST", "/api/pull", json.dumps({"model": tag, "stream": True}),
                         {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ollama.ExternalError(f"Pull failed: HTTP {response.status}")
                for line in response:
                    event = json.loads(line)
                    if not isinstance(event, dict) or "error" in event:
                        raise ollama.ExternalError(f"Cannot pull {tag}; check tag and connection")
                    if event.get("status") == "success":
                        break
                    if event.get("total"):
                        print(f"{tag}: {100 * event.get('completed', 0) // event['total']}%")
                else:
                    raise ollama.ExternalError("Pull interrupted; retry to resume")
        except (OSError, http.client.HTTPException, ValueError):
            raise ollama.ExternalError(f"Pull interrupted for {tag}; retry to resume") from None
        finally:
            conn.close()
    check_models(name)


def catalog_books():
    import xml.etree.ElementTree as ET
    conn = _connection(library_url(), 3)
    try:
        conn.request("GET", "/catalog/v2/entries?count=-1")
        with conn.getresponse() as response:
            if response.status != 200:
                return set()
            feed = ET.parse(response)
            return {link.get("href").rstrip("/").split("/")[-1]
                    for link in feed.findall(".//{*}entry/{*}link")
                    if link.get("type") == "text/html" and link.get("href")}
    except (OSError, http.client.HTTPException, ET.ParseError):
        return set()
    finally:
        conn.close()
