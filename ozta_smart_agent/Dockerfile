FROM alpine:3.23
RUN apk add --no-cache python3 smartmontools
COPY agent.py panel.py panel_data.py presentation.py protocol.py /opt/ozta-smart/
CMD ["python3", "-u", "/opt/ozta-smart/agent.py", "--local"]
