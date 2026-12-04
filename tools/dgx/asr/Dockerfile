FROM lecture-pipeline-dgx:local
WORKDIR /app
COPY lecture_pipeline ./lecture_pipeline
COPY gigaam_server.py .
RUN python -m pip install --no-deps "python-multipart==0.0.34"
ENTRYPOINT ["python", "-m", "uvicorn", "gigaam_server:app", "--host", "127.0.0.1", "--port", "18090"]
