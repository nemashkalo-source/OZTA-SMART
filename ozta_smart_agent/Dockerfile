FROM alpine:3.23
RUN apk add --no-cache python3 smartmontools
COPY agent.py /opt/ozta-smart/agent.py
CMD ["python3", "-u", "/opt/ozta-smart/agent.py", "--local"]
