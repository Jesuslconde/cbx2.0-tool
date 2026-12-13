FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/cbx2 \
    XDG_CONFIG_HOME=/home/cbx2/.config \
    XDG_STATE_HOME=/home/cbx2/.local/state \
    CBX2_UPSCALE_DIR=/home/cbx2/.local/opt/upscale-tools

# System deps:
# - p7zip-full / libarchive-tools: CBR/RAR backends for rarfile
# - libvulkan1 + mesa-vulkan-drivers: Vulkan runtime for Intel/AMD GPU upscale
#   (NVIDIA uses host-injected ICD via nvidia-container-toolkit)
# - libgomp1: runtime used by realesrgan-ncnn-vulkan builds
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      p7zip-full \
      libarchive-tools \
      libvulkan1 \
      mesa-vulkan-drivers \
      vulkan-tools \
      libgomp1 \
      libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Non-root user (UID/GID adjustable at build)
ARG UID=1000
ARG GID=1000
RUN groupadd -g "${GID}" cbx2 \
    && useradd -m -u "${UID}" -g "${GID}" -s /usr/sbin/nologin cbx2 \
    && mkdir -p /data "${CBX2_UPSCALE_DIR}" "${XDG_CONFIG_HOME}" "${XDG_STATE_HOME}" \
    && chown -R cbx2:cbx2 /home/cbx2 /data

WORKDIR /app

# Install Python deps first for better layer caching
COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt

# Copy application (model included; upscale models downloaded on demand)
COPY . .
RUN python -m pip install --no-deps .

USER cbx2
WORKDIR /data

EXPOSE 8765

# Default: web editor. Override command to use the CLI, e.g.:
#   docker run --rm -v "$PWD:/data" --entrypoint cbx2.0-tool cbx2-tool comic.cbz
ENTRYPOINT ["cbx2.0-tool-edit"]
CMD ["--host", "0.0.0.0", "--port", "8765", "--no-browser"]
