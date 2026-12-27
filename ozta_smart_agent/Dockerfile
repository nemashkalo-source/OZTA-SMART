FROM alpine:3.23
RUN apk add --no-cache python3 smartmontools sqlite-libs
COPY agent.py panel.py panel_data.py presentation.py protocol.py history.py history_ui.py /opt/ozta-smart/
CMD ["python3", "-u", "/opt/ozta-smart/agent.py", "--local"]
