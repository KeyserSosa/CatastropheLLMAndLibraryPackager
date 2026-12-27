"""LocalLLM core: the cross-platform logic behind every script and the control panel.

Layout
  paths.py      where everything lives
  util.py       running commands, logging, downloads, ports, process tracking
  platform/     everything that differs per OS (macos.py today; linux.py and windows.py next)
  services.py   start / stop / status / sync
  library.py    offline library (Kiwix ZIM) downloads
  documents.py  reference PDFs
  setup.py      apps + models, full install
  coding.py     offline coding agent + sandbox setup
  share.py      the shareable zip for friends
  cli.py        `localllm.py <command>`

Standard library only: it runs under the uv-managed Python 3.11 with no extra packages.
"""
