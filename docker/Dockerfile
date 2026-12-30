FROM ubuntu@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS base
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM base AS kiwix
RUN apt-get update && apt-get install -y --no-install-recommends 'kiwix-tools=3.7.0-*' \
    && rm -rf /var/lib/apt/lists/*
COPY docker/kiwix.py ./
RUN chmod -R a+rX /app
USER 1000:1000
CMD ["python3", "kiwix.py"]

FROM base AS panel
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
COPY core/ core/
COPY panel/ panel/
COPY localllm.py configure-webui.py kiwix_library_tool.py library-catalog.json offline-assistant-prompt.txt webui-sidebar-link.js ./
COPY docker/entrypoint.py ./
RUN chmod -R a+rX /app
ENTRYPOINT ["python3", "-I", "/app/entrypoint.py", "panel"]
CMD ["python3", "panel/server.py"]

FROM base AS gateway
COPY docker/gateway.py ./
RUN chmod 0644 /app/gateway.py
USER 1000:1000
CMD ["python3", "-I", "/app/gateway.py"]

FROM base AS webui
RUN apt-get update && apt-get install -y --no-install-recommends python3-pip libgomp1 libgl1 libglib2.0-0t64 \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m pip install --no-cache-dir --break-system-packages uv==0.9.18
ENV UV_TOOL_BIN_DIR=/usr/local/bin UV_TOOL_DIR=/opt/tools UV_PYTHON_INSTALL_DIR=/opt/python
# Pin only the CPU wheel; resolve unrelated dependencies from PyPI.
RUN uv python install 3.11 \
    && uv tool install --python 3.11 --with 'https://download-r2.pytorch.org/whl/cpu/torch-2.9.1%2Bcpu-cp311-cp311-manylinux_2_28_x86_64.whl#sha256=3de2adb9b4443dc9210ef1f1b16da3647ace53553166d6360bbbd7edd6f16e4d' open-webui==0.14.3 \
    && /opt/tools/open-webui/bin/python -c "import torch; assert torch.version.cuda is None" \
    && uv cache clean
COPY docker/entrypoint.py ./
RUN chmod -R a+rX /app /opt/tools /opt/python
COPY docker/webui.py core/sidebar.py webui-sidebar-link.js ./
RUN chmod 0644 /app/webui.py /app/sidebar.py /app/webui-sidebar-link.js
ENTRYPOINT ["python3", "-I", "/app/entrypoint.py", "webui"]
CMD ["/opt/tools/open-webui/bin/python", "-I", "/app/webui.py"]
