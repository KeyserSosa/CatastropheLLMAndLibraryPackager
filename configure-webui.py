#!/usr/bin/env python3
"""
Connects Open WebUI to the offline library: installs/updates the Kiwix search tool and
creates/updates the "Offline Assistant" model. Safe to run repeatedly (start.sh runs it).
Standard library only.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from core.platform import current as platform  # noqa: E402  (sandbox details differ per OS)
from core import compose, ollama  # noqa: E402
from core import paths as P  # noqa: E402
WEBUI = compose.webui_url() if compose.enabled() else os.environ.get("WEBUI_URL", "http://127.0.0.1:3000")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
TOOL_ID = "offline_library"
MODEL_ID = "offline-assistant"
# First of these that is installed in Ollama becomes the base model.
BASE_MODELS = ["qwen4:35b-a3b", "qwen3.6:35b", "qwen3:30b", "qwen3-coder:30b", "qwen3.8:27b", "qwen3:14b", "qwen3:8b", "qwen3:4b"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def open_request(request, timeout):
    if compose.enabled():
        return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect).open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def http_error(error):
    with error:
        try:
            return error.code, json.loads(error.read() or b"null")
        except Exception:
            return error.code, None


def error_detail(response):
    # The panel displays setup logs. Never echo WebUI response bodies there.
    return "" if compose.enabled() else f": {response}"


def req(method, path, body=None, token=None, base=WEBUI, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(base + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", f"Bearer {token}")
    try:
        with open_request(r, timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return http_error(e)


def wait_for_webui(seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if req("GET", "/health", timeout=5)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(3)
    return False


def install_sidebar_link():
    """Adds the "Offline Library" sidebar item. Open WebUI rewrites its static folder on every start,
    so this runs after each start; it's added to Open WebUI's own loader.js between markers."""
    static = os.environ.get("WEBUI_STATIC_DIR", P.WEBUI_STATIC)
    loader = os.path.join(static, "loader.js")
    addon_path = os.path.join(HERE, "webui-sidebar-link.js")
    if not (os.path.isdir(static) and os.path.exists(addon_path)):
        print("  !! sidebar link not added (chat's static folder not found)")
        return
    begin, end = "/* >>> LocalLLM sidebar link >>> */", "/* <<< LocalLLM sidebar link <<< */"
    current = ""
    if os.path.exists(loader):
        with open(loader) as f:
            current = f.read()
    if begin in current:
        current = current[: current.index(begin)] + current[current.index(end) + len(end):] if end in current else current[: current.index(begin)]
    with open(addon_path) as f:
        addon = f.read()
    if compose.enabled():
        addon = addon.replace("/* library origin */ null", json.dumps(compose.public_library_url() + "/"))
    with open(loader, "w") as f:
        f.write(current.rstrip() + "\n" + begin + "\n" + addon + "\n" + end + "\n")
    print("  ✓ Offline Library link added to the chat sidebar")

DOC_EXTS = (".pdf", ".txt", ".md", ".docx", ".epub", ".html", ".htm")
KB_NAME = "Offline Documents"


def upload_file(path, token, timeout=1800):
    """Multipart upload with the standard library; Open WebUI extracts the text before returning."""
    boundary = "----LocalLLM" + os.urandom(8).hex()
    name = os.path.basename(path)
    with open(path, "rb") as f:
        data = f.read()
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n").encode()
    body = head + data + f"\r\n--{boundary}--\r\n".encode()
    r = urllib.request.Request(WEBUI + "/api/v1/files/?process=true&process_in_background=false", data=body, method="POST")
    r.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    r.add_header("Authorization", f"Bearer {token}")
    try:
        with open_request(r, timeout) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        return http_error(e)


def sync_documents(token):
    """Loads every document under ./documents into the "Offline Documents" knowledge collection.
    Files are matched by name, so re-running only adds new ones. Returns the collection, or None."""
    docs_dir = P.DOCS
    files = []
    for root, _, names in os.walk(docs_dir):
        for n in sorted(names):
            if n.lower().endswith(DOC_EXTS) and not n.startswith("."):
                files.append(os.path.join(root, n))
    if not files:
        print("  ·  no documents yet (run get-documents.sh, or put PDFs in documents/)")
        return None

    code, res = req("GET", "/api/v1/knowledge/", token=token)
    items = res.get("items", res) if isinstance(res, dict) else (res or [])
    kb = next((k for k in items if isinstance(k, dict) and k.get("name") == KB_NAME), None)
    if not kb:
        code, kb = req("POST", "/api/v1/knowledge/create", {
            "name": KB_NAME,
            "description": "Reference PDFs from documents/: Where There Is No Doctor, US Army first aid, survival and water manuals, and anything you add.",
            "access_grants": [],
        }, token=token)
        if code != 200 or not kb:
            print(f"  !! couldn't create the {KB_NAME} collection ({code}){error_detail(kb)}")
            return None
    kid = kb["id"]

    have, page = set(), 1
    while True:
        code, res = req("GET", f"/api/v1/knowledge/{kid}/files?page={page}", token=token)
        batch = (res or {}).get("items", []) if isinstance(res, dict) else []
        for f in batch:
            have.add(f.get("filename") or (f.get("meta") or {}).get("name"))
        if len(batch) < 30:
            break
        page += 1

    ledger_path = os.path.join(P.LOGS, ".documents-loaded.json")
    try:
        ledger = json.load(open(ledger_path))
    except Exception:
        ledger = {}
    if ledger.get("_kb") != kid:  # a different/new collection: start the record fresh
        ledger = {"_kb": kid}
    todo = [p for p in files if os.path.basename(p) not in have and ledger.get(os.path.relpath(p, docs_dir)) != os.path.getsize(p)]
    if not todo:
        print(f"  ✓ {KB_NAME}: {len(files)} documents, all loaded")
        return {"type": "collection", "id": kid, "name": KB_NAME}
    print(f"  ·  loading {len(todo)} new document(s) into {KB_NAME} (first time can take several minutes)...")
    ok = 0
    for i, path in enumerate(todo, 1):
        name = os.path.basename(path)
        print(f"     [{i}/{len(todo)}] {name[:70]}", flush=True)
        done, last = False, ""
        for attempt in range(3):  # the embedding model occasionally restarts mid-request; retry
            code, f = upload_file(path, token)
            if code != 200 or not f or not f.get("id"):
                last = f"upload failed ({code}){error_detail(f)}"
            else:
                code, res = req("POST", f"/api/v1/knowledge/{kid}/file/add", {"file_id": f["id"]}, token=token, timeout=1800)
                detail = (res or {}).get("detail", res) if isinstance(res, dict) else res
                if code == 200 or "Duplicate content" in str(detail):  # duplicate = already searchable
                    done = True
                    break
                last = f"couldn't add ({code}){error_detail(detail)}"
                req("DELETE", f"/api/v1/files/{f['id']}", token=token)  # don't leave a stray copy behind
            time.sleep(10 * (attempt + 1))
        if done:
            ok += 1
            ledger[os.path.relpath(path, docs_dir)] = os.path.getsize(path)
            with open(ledger_path, "w") as lf:
                json.dump(ledger, lf)
        else:
            print(f"  !! {name}: {last}")
    print(f"  ✓ {KB_NAME}: added {ok} of {len(todo)} new document(s)" if ok == len(todo)
          else f"  !! {KB_NAME}: added {ok} of {len(todo)}; re-run start.sh to retry the rest")
    return {"type": "collection", "id": kid, "name": KB_NAME}

TERMINAL_LAUNCH = 'nohup "$ROOT/bin/open-terminal" run'
TERMINAL_REFUSE = """#!/bin/sh
# LocalLLM: the sandbox self-test failed, so the AI terminal is disabled. Run start.sh after fixing it.
echo "LocalLLM: AI terminal disabled because its sandbox check failed (see logs/configure.log)" >&2
exit 1
"""


def allowed_folders():
    out = []
    try:
        for line in open(P.ALLOWED_FOLDERS):
            line = line.split("#", 1)[0].strip()
            if line and os.path.isdir(line):
                out.append(os.path.realpath(line))
    except FileNotFoundError:
        pass
    return out


def sync_folder_links(workspace):
    """workspace/ gets a shortcut to each allowed folder, so the AI (and the chat's file browser) can find them."""
    wanted = {}
    for f in allowed_folders():
        name = os.path.basename(f.rstrip("/")) or "folder"
        base, n = name, 2
        while name in wanted or (os.path.exists(os.path.join(workspace, name)) and not os.path.islink(os.path.join(workspace, name))):
            name = f"{base}-{n}"; n += 1
        wanted[name] = f
    for entry in os.listdir(workspace):
        p = os.path.join(workspace, entry)
        if os.path.islink(p) and (entry not in wanted or os.path.realpath(p) != wanted[entry]):
            os.remove(p)
    for name, target in wanted.items():
        p = os.path.join(workspace, name)
        if not os.path.lexists(p):
            os.symlink(target, p)
    return wanted


def ensure_terminal(token):
    """Sets up Open WebUI's "Local" machine (Open Terminal) so it runs inside the sandbox in workspace/.
    Installs it the first time (needs internet). Every start: re-applies the sandbox wrapper, locks
    the launcher so Open WebUI can't silently rewrite it, and disables the terminal if the sandbox
    self-test fails (fail closed)."""
    workspace = P.WORKSPACE
    os.makedirs(workspace, exist_ok=True)
    workspace = os.path.realpath(workspace)
    links = sync_folder_links(workspace)
    online = os.environ.get("LOCALLLM_ONLINE") == "1"
    machines_dir = os.path.expanduser("~/.open-webui")

    code, res = req("GET", "/api/v1/machines/local", token=token)
    if code != 200:
        print(f"  ·  AI terminal: this chat version doesn't offer local machines ({code}); skipping")
        return
    if not (res or {}).get("added"):
        if not online:
            print("  ·  AI terminal not installed yet: run start.sh once while online")
            return
        mid = "m_" + os.urandom(4).hex()
        code, r2 = req("POST", "/api/v1/machines/local",
                       {"id": mid, "name": "This computer (sandboxed workspace)", "start_dir": workspace}, token=token)
        if code != 200:
            print(f"  !! couldn't start installing the AI terminal ({code}): {r2}")
            return
        print("  ·  installing the AI terminal (Open Terminal, one-time download)", end="", flush=True)
        root = os.path.join(machines_dir, mid)
        for _ in range(300):
            if os.path.exists(os.path.join(root, "version")) and os.path.exists(os.path.join(root, "start.sh")):
                break
            time.sleep(2)
            print(".", end="", flush=True)
        print()
        if not os.path.exists(os.path.join(root, "start.sh")):
            print("  !! AI terminal install didn't finish; see Admin > Machines in the chat, then re-run start.sh")
            return

    roots = sorted(os.path.join(machines_dir, d) for d in (os.listdir(machines_dir) if os.path.isdir(machines_dir) else [])
                   if os.path.exists(os.path.join(machines_dir, d, "start.sh")))
    plat = platform()
    sandboxed, older = plat.terminal_launch()
    for root in roots:
        mid = os.path.basename(root)
        start = os.path.join(root, "start.sh")
        plat.unlock_file(start)
        body = open(start).read()
        cur_dir = open(os.path.join(root, "start_dir")).read().strip() if os.path.exists(os.path.join(root, "start_dir")) else ""
        # Regenerate the launcher (and point sessions at workspace/) through Open WebUI if needed
        if cur_dir != workspace or "open-terminal run" not in body:
            flags = open(os.path.join(root, "flags")).read() if os.path.exists(os.path.join(root, "flags")) else ""
            c, r = req("POST", f"/api/v1/machines/managed/{mid}/configure", {"start_dir": workspace, "flags": flags},
                       token=token, timeout=300)
            if c != 200:
                print(f"  !! couldn't point the AI terminal at workspace/ ({c}): {r}")
            body = open(start).read()
        # Sandbox profile + self-test
        prof = os.path.join(root, plat.terminal_profile_name)
        old_prof = open(prof, "rb").read() if os.path.exists(prof) else b""
        try:
            ok = plat.make_sandbox_profile("terminal", prof, workspace, root)
            fails, check_out = plat.sandbox_check("terminal", root, capture_output=True)
        except SystemExit as e:   # this OS has no sandbox support yet
            ok, fails, check_out = False, 1, f"  !! {e}\n"
        with open(os.path.join(P.LOGS, "configure.log"), "a") as lf:
            lf.write(check_out)
        ok = ok and fails == 0
        old_variant = next((v for v in older if v in body), None)
        if ok and sandboxed in body:
            new = body
        elif ok and old_variant:
            new = body.replace(old_variant, sandboxed)
        elif ok and TERMINAL_LAUNCH in body:
            new = body.replace(TERMINAL_LAUNCH, sandboxed)
        else:
            new = TERMINAL_REFUSE
        new_prof = open(prof, "rb").read() if os.path.exists(prof) else b""
        strip = lambda t: b"\n".join(l for l in t.splitlines() if not l.startswith(b";; Generated"))
        if new != body:
            with open(start, "w") as f:
                f.write(new)
        if new != body or strip(new_prof) != strip(old_prof):
            subprocess.run([os.path.join(root, "stop.sh")], capture_output=True)  # next use restarts it with the new rules
        plat.lock_file(start)  # Open WebUI can't rewrite it behind our back; upgrades go through start.sh
        if new is TERMINAL_REFUSE:
            reason = "sandbox self-test failed" if not ok else "unexpected launcher format (newer Open WebUI?)"
            print(f"  !! AI terminal DISABLED: {reason}. Details: logs/configure.log")
            for line in check_out.splitlines():
                if "!!" in line:
                    print("    " + line.strip())
        else:
            extra = f" + {len(links)} folder(s) you allowed" if links else ""
            print(f"  ✓ AI terminal sandboxed: sees only workspace/{extra}; no internet")


def external_connection_ok(token):
    """Saved WebUI connections can take precedence over the launch environment."""
    try:
        code, config = req("GET", "/ollama/config", token=token)
    except Exception:
        # Transport and decoding errors may contain private connection details.
        return False
    if code != 200 or not isinstance(config, dict) or config.get("ENABLE_OLLAMA_API") is not True:
        return False
    urls = config.get("OLLAMA_BASE_URLS")
    if not isinstance(urls, list) or len(urls) != 1:
        return False
    allowed = [f"http://{host}:{P.OLLAMA_PORT}{suffix}"
               for host in ("127.0.0.1", "localhost") for suffix in ("", "/")]
    if compose.enabled():
        provider = compose.provider_url()
        allowed = [provider, provider + "/"]
    # Don't trust per-connection overrides we can't verify.
    overrides = config.get("OLLAMA_API_CONFIGS")
    if urls[0] not in allowed or overrides not in ({}, {"0": {}}, {"0": {"enable": True}}):
        return False
    if not compose.enabled():
        return True

    # WebUI persists the retrieval provider independently of chat connections.
    code, embedding = req("GET", "/api/v1/retrieval/embedding", token=token)
    if code != 200 or not isinstance(embedding, dict):
        return False
    connection = embedding.get("ollama_config")
    return (embedding.get("RAG_EMBEDDING_ENGINE") == "ollama"
            and embedding.get("RAG_EMBEDDING_MODEL") in ("nomic-embed-text", "nomic-embed-text:latest")
            and isinstance(connection, dict) and connection.get("url") in allowed)


def library_tool_source():
    with open(os.path.join(HERE, "kiwix_library_tool.py")) as f:
        content = f.read()
    if compose.enabled():
        origins = (compose.library_url(), compose.public_library_url())
        content = content.replace("http://localhost:8090", origins[1])
        content = content.replace("DEPLOYMENT = None", f"DEPLOYMENT = {origins!r}")
    return content


def assistant_ready(name):
    """Check persisted routing, selected base, active tool and default, not a past job result."""
    try:
        static = os.environ.get("WEBUI_STATIC_DIR", P.WEBUI_STATIC)
        with open(os.path.join(static, "loader.js")) as f:
            if compose.public_library_url() + "/" not in f.read():
                return False
        code, auth = req("POST", "/api/v1/auths/signin", {"email": "", "password": ""}, timeout=5)
        if code != 200 or not auth.get("token") or not external_connection_ok(auth["token"]):
            return False

        def get(path):
            status, data = req("GET", path, token=auth["token"], timeout=5)
            return data if status == 200 else {}

        model = get(f"/api/v1/models/model?id={MODEL_ID}")
        return (model.get("is_active") is True and model.get("base_model_id") == ollama.canonical(name)
                and TOOL_ID in model["meta"]["toolIds"]
                and get(f"/api/v1/tools/id/{TOOL_ID}").get("content") == library_tool_source()
                and get("/api/v1/configs/models").get("DEFAULT_MODELS") == MODEL_ID)
    except Exception:
        return False


def main(candidate=None, pull=False):
    try:
        if compose.enabled():
            main_model = compose.validate_model(candidate) if candidate is not None else compose.selected_model()
            if not main_model:
                print("  !! Select a chat model in the panel first.")
                return 1
            if not pull:
                compose.check_models(main_model)
            P.ensure_dirs()
        else:
            main_model = ollama.external_model()
            if main_model:
                ollama.check_external(main_model)
    except (ollama.ExternalError, ValueError) as e:
        print(f"  !! {e}")
        return 1
    wait = 60 if candidate else (int(sys.argv[1]) if len(sys.argv) > 1 else 240)
    if not wait_for_webui(wait):
        print("  !! Open WebUI unavailable; retry later." if compose.enabled() else
              "  !! Open WebUI didn't come up; run `bash start.sh` again later.")
        return 1

    if not main_model:
        install_sidebar_link()

    # No-login mode: sign-in with empty credentials returns the built-in admin's token.
    code, res = req("POST", "/api/v1/auths/signin", {"email": "", "password": ""})
    token = (res or {}).get("token")
    if not token:
        print(f"  !! couldn't sign in to Open WebUI ({code}). Is login turned on?")
        return 1

    if main_model:
        if not external_connection_ok(token):
            print("  !! Cannot verify external Ollama in Open WebUI. Check Admin Settings > Connections.")
            return 1
        if pull:
            try:
                compose.pull_missing(main_model)
            except (ollama.ExternalError, ValueError) as e:
                print(f"  !! {e}")
                return 1
            # Recheck routing and obtain a fresh session after a long transfer.
            return main(candidate)
        install_sidebar_link()

    # 1. Library tool
    content = library_tool_source()
    tool = {
        "id": TOOL_ID,
        "name": "Offline Library (Kiwix)",
        "content": content,
        "meta": {"description": "Search and read the local Wikipedia, Stack Overflow, DevDocs and other offline collections."},
        "access_grants": [],
    }
    code, existing = req("GET", f"/api/v1/tools/id/{TOOL_ID}", token=token)
    if code == 200 and existing:
        if existing.get("content") == content:
            print("  ✓ library tool up to date")
        else:
            code, res = req("POST", f"/api/v1/tools/id/{TOOL_ID}/update", tool, token=token)
            if compose.enabled() and code != 200:
                print(f"  !! tool update failed ({code})")
                return 1
            print("  ✓ library tool updated" if code == 200 else f"  !! tool update failed ({code}): {res}")
    else:
        code, res = req("POST", "/api/v1/tools/create", tool, token=token)
        print("  ✓ library tool installed" if code == 200 else f"  !! tool install failed ({code}){error_detail(res)}")
        if code != 200:
            return 1

    # 2. Offline Assistant model
    if main_model:
        base = ollama.canonical(main_model)
    else:
        try:
            from core.hardware import chosen
            BASE_MODELS.insert(0, chosen()["main"])
        except Exception:
            pass
        try:
            _, tags = req("GET", "/api/tags", base=OLLAMA, timeout=10)
            installed = {m["name"] for m in (tags or {}).get("models", [])}
        except Exception:
            installed = set()
        base = next((m for m in BASE_MODELS if m in installed), None)
    if not base:
        print("  !! no suitable base model in Ollama yet; run setup.sh, then start.sh again.")
        return 1
    knowledge = sync_documents(token)
    with open(os.path.join(HERE, "offline-assistant-prompt.txt")) as f:
        system = f.read().strip().replace("{LOCALLLM_DIR}", HERE)
    if compose.enabled():
        system = system.partition("\nOffline software library:")[0].strip()
        system = system.replace("this Mac", "this computer").replace("localhost:8090", f"localhost:{P.LIBRARY_PORT}")
        if not knowledge:
            system = "\n\n".join(p for p in system.split("\n\n") if not p.startswith("You also have an attached"))
    model = {
        "id": MODEL_ID,
        "base_model_id": base,
        "name": "Offline Assistant",
        "meta": {
            "description": f"{base} + your offline library (Wikipedia, Stack Overflow, DevDocs…). Works without internet.",
            "toolIds": [TOOL_ID],
            "knowledge": [knowledge] if knowledge else [],
            "capabilities": {"vision": False, "citations": True, "status_updates": True},
        },
        "params": {"system": system, "function_calling": "native"},
        "access_grants": [],
        "is_active": True,
    }
    code, existing = req("GET", f"/api/v1/models/model?id={MODEL_ID}", token=token)
    if code == 200 and existing:
        code, res = req("POST", "/api/v1/models/model/update", model, token=token)
        print(f"  ✓ Offline Assistant updated (base {base})" if code == 200 else f"  !! model update failed ({code}){error_detail(res)}")
    else:
        code, res = req("POST", "/api/v1/models/create", model, token=token)
        print(f"  ✓ Offline Assistant created (base {base})" if code == 200 else f"  !! model create failed ({code}){error_detail(res)}")

    if main_model and code != 200:
        return 1

    # AI terminal (Open Terminal) inside the sandbox
    try:
        if not compose.enabled():
            ensure_terminal(token)
    except Exception as e:  # never leave start.sh half-done; report and carry on
        print(f"  !! AI terminal setup error: {e}")

    # 3. Turn off the "Follow up" suggested questions under each answer
    code, sm = req("GET", "/api/v1/system_model/config", token=token)
    if code == 200 and isinstance(sm, dict):
        if sm.get("ENABLE_FOLLOW_UP_GENERATION", True):
            sm["ENABLE_FOLLOW_UP_GENERATION"] = False
            c2, _ = req("POST", "/api/v1/system_model/config/update", sm, token=token)
            print("  ✓ follow-up suggestions turned off" if c2 == 200 else f"  !! couldn't turn off follow-up suggestions ({c2})")
    else:
        print(f"  !! couldn't read chat settings ({code}); follow-up suggestions left as they are")

    # 4. Make it the default model for new chats
    code, cfg = req("GET", "/api/v1/configs/models", token=token)
    if code == 200 and isinstance(cfg, dict):
        if cfg.get("DEFAULT_MODELS") != MODEL_ID:
            cfg["DEFAULT_MODELS"] = MODEL_ID
            c2, _ = req("POST", "/api/v1/configs/models", cfg, token=token)
            print("  ✓ Offline Assistant is now the default model" if c2 == 200 else f"  !! couldn't set default model ({c2})")
            if compose.enabled() and c2 != 200:
                return 1
    elif compose.enabled():
        print(f"  !! couldn't verify the default model ({code})")
        return 1
    return 0


if __name__ == "__main__":
    try:
        if compose.enabled() and len(sys.argv) == 3 and sys.argv[1] in ("--select", "--pull"):
            name = compose.validate_model(sys.argv[2])
            if main(name, sys.argv[1] == "--pull") or not assistant_ready(name):
                print("Assistant setup not verified; retry configuration.")
                sys.exit(1)
            compose.check_models(name)
            compose.select_model(name)
            print("Offline Assistant ready")
            sys.exit(0)
        sys.exit(main())
    except Exception:
        if not compose.enabled():
            raise
        print("  !! Could not configure Open WebUI. Check service availability and deployment settings.")
        sys.exit(1)
