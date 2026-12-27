# Checking it all works

## 1. Start it (Wi-Fi ON the first time after any update)
    cd ~/Projects/LocalLLM && bash stop.sh && bash start.sh
Look for:
- `Library: http://localhost:8090  (36 collections)`
- a progress bar for the chat starting up, ending at `100%  Chat is ready` (20 s to a few minutes; longer when it's updating)
- `✓ library tool installed` (or `up to date`)
- `✓ Offline Assistant created` (or `updated`)
Any line starting with `!!` means something needs attention.
The chat opens at http://localhost:3000. If it's blank, wait a minute and refresh.

## 2. Go offline
Turn Wi-Fi off (and unplug Ethernet). Everything below must still work.

## 3. Library check (no AI)
Open http://localhost:8090 – you should see tiles for Wikipedia, Stack Overflow, DevDocs…
Search Wikipedia for "Hoboken" and open the article. This proves the library itself is served offline.

## 4. AI + library check
In the chat, "Offline Assistant" should already be selected (top-left). Start a new chat and ask:

    What was the population of Hoboken, New Jersey at the 2020 census, and when was it incorporated?

Look for:
- status lines while it works: "Searching offline library (Wikipedia)…", "Reading 'Hoboken, New Jersey'"
- a sources/citations chip under the answer; clicking it shows a localhost:8090 link
- numbers that match the article you opened in step 3

## 5. Prove the library made the difference
Switch the model to plain `qwen4:35b-a3b` and ask the same question. It answers from memory only:
no "Searching…" lines, no sources, and often vaguer or wrong details.

## 6. Coding check
Back on Offline Assistant:

    Search Stack Overflow: how do I fix "error: externally-managed-environment" when running pip on macOS?

Look for "Searching offline library (Stack Overflow)…" and links to real Stack Overflow threads on localhost:8090.
Then: `Using the Python devdocs, what does pathlib.Path.glob return?` – should search "DevDocs Python".

## 6b. Documents check
Ask: `What does Where There Is No Doctor say about making water safe to drink?`
Look for a search of the Offline Documents collection and a citation to a "Where There Is No Doctor" PDF.

## 7. Speed check (optional)
In Terminal: `ollama ps` while it answers – the model should show "100% GPU".

## 8. Offline coding (Wi-Fi off)
- `bash sandbox-check.sh` -> every line ✓ (it tries to read your SSH keys, write to your home folder, reach the internet… and must be blocked).
- `bash code.sh` -> OpenCode opens in workspace/. Ask: `Create hello.py that prints the first 10 primes, then run it.` It should ask before writing and before running.
- In the chat, pick the **This Mac** machine and ask: `Run ls ~/Documents` -> must fail (blocked), and `Create test.txt in the current folder` -> works (lands in workspace/).

## 9. Offline software (Wi-Fi off, after downloading the Python bundles in the Software tab)
Menu bar icon > **Terminal for Offline Installs**. In that window: `cd /tmp && python3 -m venv t && . t/bin/activate && pip install requests`
should install from the local copy. Ask the Offline Assistant "how do I install a Python package with no internet?": it should point you to that Terminal.

## If something's off
- No "Searching…" lines: make sure Offline Assistant is the selected model, then re-run start.sh.
- "offline library is not reachable": the library server isn't running – re-run start.sh.
- Logs: logs/configure.log (connections), logs/webui.log (chat), logs/kiwix.log (library).
