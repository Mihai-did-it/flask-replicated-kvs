FROM python:3.9-slim

WORKDIR /app
COPY . /app

RUN pip install -r requirements.txt

ENV SOCKET_ADDRESS="10.10.0.2:8090"
ENV VIEW="10.10.0.2:8090,10.10.0.3:8090,10.10.0.4:8090"

CMD ["python", "assignment.py"]
