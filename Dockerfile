FROM python:3.8-slim
ADD . /c-level
WORKDIR /c-level
RUN pip install -r requirements.txt
# ENTRYPOINT ["python"]
# CMD ["app.py"]
CMD ["streamlit", "run", "app.py", "--server.port=5000", "--server.address=0.0.0.0"]
