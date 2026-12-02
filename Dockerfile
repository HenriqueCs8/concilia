# 1) monta o pacote
FROM python:3.13-slim AS build
WORKDIR /src
RUN pip install --no-cache-dir build==1.2.2
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m build --wheel --outdir /dist

# 2) imagem final, só com o que roda
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CONCILIA_MAX_UPLOAD_MB=10

RUN useradd --create-home --uid 10001 concilia
COPY --from=build /dist/*.whl /tmp/
RUN pip install /tmp/*.whl && rm /tmp/*.whl

USER concilia
WORKDIR /home/concilia
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]

CMD ["uvicorn", "concilia.api:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
