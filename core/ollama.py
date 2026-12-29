"""Explicit ownership of the local Ollama endpoint."""
import http.client
import json
import os
import re
import sys

from . import paths


class ExternalError(RuntimeError):
    pass


def external_model() -> str | None:
    if not sys.platform.startswith('linux'):
        return None
    path = os.path.join(paths.STATE, 'external-ollama.json')
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        if not os.path.islink(path):
            return None
        raise ExternalError(f'Broken link: {path}')
    except (OSError, ValueError) as e:
        raise ExternalError(f'Cannot read {path}: {e}') from e
    main = data.get('main') if isinstance(data, dict) else None
    if not isinstance(main, str) or not re.fullmatch(r'(?:[\w.-]+/)*[\w][\w.-]*(?::[\w.-]+)?', main, re.ASCII):
        raise ExternalError(f'{path}: expected a local model tag in "main"')
    return main


def canonical(name):
    return name if ':' in name.rsplit('/', 1)[-1] else name + ':latest'


def has_tag(name: str, tags: set[str]) -> bool:
    return any(canonical(tag) == canonical(name) for tag in tags)


def validate_tags(main, data):
    models = data.get('models') if isinstance(data, dict) else None
    if not isinstance(models, list) or not all(isinstance(m, dict) and isinstance(m.get('name'), str)
                                               and m['name'].strip() for m in models):
        raise ExternalError('Invalid external Ollama /api/tags response')
    tags = {m['name'] for m in models}
    missing = [name for name in (main, 'nomic-embed-text') if not has_tag(name, tags)]
    if missing:
        raise ExternalError('External Ollama missing models: ' + ', '.join(missing))


def check_external(main: str) -> None:
    # Direct connection: never follow redirects or use a proxy for the local inventory.
    endpoint = f'127.0.0.1:{paths.OLLAMA_PORT}'
    conn = http.client.HTTPConnection(endpoint, timeout=5)
    try:
        conn.request('GET', '/api/tags')
        with conn.getresponse() as response:
            if response.status != 200:
                raise ExternalError(f'External Ollama {endpoint}/api/tags: HTTP {response.status}')
            validate_tags(main, json.load(response))
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise ExternalError(f'Cannot read external Ollama {endpoint}/api/tags: {e}') from e
    finally:
        conn.close()
