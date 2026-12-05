FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY examples/ ./examples/

ENV PYTHONPATH=/app/src
ENV PORT=7860
EXPOSE 7860

CMD ["uvicorn", "fixpilot.app:app", "--host", "0.0.0.0", "--port", "7860"]
