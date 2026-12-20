FROM python:3.12-slim

RUN groupadd --gid 1000 steward \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin steward

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY steward.py .

USER steward

CMD ["python", "-u", "steward.py"]