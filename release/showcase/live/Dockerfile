FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 HF_HOME=/home/studio/.cache/huggingface PYTHONUNBUFFERED=1
RUN useradd -m -u 1000 studio
WORKDIR /home/studio/app
COPY requirements.txt .
RUN pip install --no-cache-dir gunicorn==23.0.0 -r requirements.txt
COPY --chown=studio:studio . .
USER studio
EXPOSE 7860
CMD ["gunicorn", "--bind", "0.0.0.0:7860", "--workers", "1", "--threads", "4", "--timeout", "900", "app:app"]
