FROM python:3.12-slim
WORKDIR /opt/mbox
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY *.py ./
RUN useradd --create-home mailreader && mkdir /input /output && chown mailreader /output
USER mailreader
ENV MBOX_MCP_INPUT_ROOTS=/input MBOX_MCP_OUTPUT_ROOTS=/output PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "server.py"]
