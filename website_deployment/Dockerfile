FROM python:3.12-slim

ARG TARGETARCH
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp/pridelogix-mpl
WORKDIR /app
COPY requirements.txt ./
RUN if [ "$TARGETARCH" = "amd64" ]; then \
      pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.7.1; \
    fi && pip install --no-cache-dir -r requirements.txt

RUN groupadd --gid 10001 scheduler && useradd --uid 10001 --gid 10001 --no-create-home scheduler \
    && mkdir -p /var/lib/pridelogix /models && chown scheduler:scheduler /var/lib/pridelogix /models
COPY pridelogix/ ./pridelogix/
COPY website_deployment/ ./website_deployment/
COPY model_training/__init__.py model_training/settings.py model_training/description.json ./model_training/
ENV PRIDELOGIX_DB=/var/lib/pridelogix/schedule.db PRIDELOGIX_MODELS=/models
USER scheduler
EXPOSE 8000
CMD ["python", "-m", "pridelogix", "serve", "--host", "0.0.0.0"]
