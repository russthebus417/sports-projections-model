FROM python:3.12-slim
WORKDIR /service
COPY live_backend/requirements.txt /service/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY live_backend /service/live_backend
ENV PYTHONUNBUFFERED=1
ENV PORT=8000
EXPOSE 8000
# One process/instance; add a shared state store before horizontal scaling.
CMD ["sh", "-c", "exec uvicorn live_backend.server:app --host 0.0.0.0 --port \"$PORT\" --workers 1"]
