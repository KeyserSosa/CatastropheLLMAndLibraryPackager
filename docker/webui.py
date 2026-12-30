import os
import secrets

import uvicorn

os.environ['FROM_INIT_PY'] = 'true'
from open_webui import env

# WebUI imports the signing key by value. Sessions last one server process.
env.WEBUI_SECRET_KEY = secrets.token_urlsafe(48)
# env computes both defaults at import, before the process key is available.
env.OAUTH_SESSION_TOKEN_ENCRYPTION_KEY = env.WEBUI_SECRET_KEY
env.OAUTH_CLIENT_INFO_ENCRYPTION_KEY = env.WEBUI_SECRET_KEY
from open_webui.main import app

# WebUI replaces the static loader during import. Restore the link before serving.
from pathlib import Path
import runpy

app_dir = Path(__file__).parent
install = runpy.run_path(str(app_dir / 'sidebar.py'))['install']
install(os.environ['STATIC_DIR'], app_dir / 'webui-sidebar-link.js', os.environ['LIBRARY_PORT'])

uvicorn.run(app, host='0.0.0.0', port=8080, workers=1)
