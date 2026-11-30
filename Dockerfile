FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1
ENV TZ=Asia/Tokyo

WORKDIR /app

# ffmpeg: 音声再生変換 / libopus0: Discord ボイス接続
# open-jtalk 系: ojtalk 音声用（辞書と hts voice はホストからマウントする）
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libopus0 open-jtalk && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["python", "-u", "main.py"]
