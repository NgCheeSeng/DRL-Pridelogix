FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt

RUN groupadd --gid 10001 scheduler && useradd --uid 10001 --gid 10001 --no-create-home scheduler \
    && mkdir -p /var/lib/pridelogix && chown scheduler:scheduler /var/lib/pridelogix
COPY pridelogix/ ./pridelogix/
COPY website_deployment/ ./website_deployment/
ENV PRIDELOGIX_DB=/var/lib/pridelogix/schedule.db
USER scheduler
EXPOSE 8000
CMD ["python", "-m", "pridelogix", "serve", "--host", "0.0.0.0"]
