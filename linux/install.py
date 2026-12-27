#!/usr/bin/env python3
"""Install a separate Linux monitoring service; never modify other services."""
import argparse, hashlib, ipaddress, json, os, re, secrets, shutil, ssl, subprocess, sys
from pathlib import Path

BASE=Path("/opt/ozta-smart-agent"); ETC=Path("/etc/ozta-smart-agent")
UNIT=Path("/etc/systemd/system/ozta-smart-agent.service")
UNIT_NAME=UNIT.name
PORT=9108
def run(*argv):
    return subprocess.run(argv,check=True)
def root():
    if os.geteuid()!=0: raise SystemExit("Запустіть від root (sudo).")
def show():
    cfg=json.loads((ETC/"config.json").read_text())
    cert=ssl.PEM_cert_to_DER_cert((ETC/"agent.crt").read_text())
    print("Назва:",cfg["name"]);print("IP:",cfg["bind"]);print("Порт:",cfg["port"])
    print("Токен (вставляти лише в HA, не в чат):",cfg["token"])
    print("Відбиток TLS SHA-256:",hashlib.sha256(cert).hexdigest())
def install():
    for cmd in ("smartctl","openssl","systemctl","ip"):
        if not shutil.which(cmd): raise SystemExit("Відсутня команда "+cmd+". Встановіть потрібні пакети, далі повторіть.")
    if any(p.exists() or p.is_symlink() for p in (BASE,ETC,UNIT)):
        raise SystemExit("Знайдено існуючий OZTA SMART. Нічого не змінено.")
    if shutil.which("smartctl")!="/usr/sbin/smartctl" and not Path("/usr/sbin/smartctl").is_file():
        raise SystemExit("Очікується /usr/sbin/smartctl (Debian/Ubuntu).")
    ip_data=json.loads(subprocess.check_output(["ip","-j","-4","addr","show"],text=True))
    addresses=[a["local"] for iface in ip_data for a in iface.get("addr_info",[]) if a.get("scope")=="global"]
    print("Адреси машини:",", ".join(addresses))
    name=input("Назва машини (наприклад OMV або SERVER): ").strip()
    ip=input("IPv4 цієї машини для HA: ").strip()
    address=ipaddress.ip_address(ip)
    if not name or len(name)>80 or any(ord(c)<32 for c in name): raise SystemExit("Некоректна назва")
    if ip not in addresses or address.version!=4 or not address.is_private or address.is_loopback or address.is_reserved or address.is_multicast:
        raise SystemExit("Оберіть наявну приватну адресу LAN.")
    import socket
    with socket.socket() as s:
        try:s.bind((ip,PORT))
        except OSError: raise SystemExit("Порт зайнятий. Нічого не змінено.")
    print(f"Створити тільки службу {UNIT_NAME}, {ip}:{PORT}? SMART Sniffer не змінюється.")
    if input("Введіть YES: ").strip()!="YES": raise SystemExit("Скасовано.")
    created=[]
    try:
        os.umask(0o077)
        BASE.mkdir(mode=0o755); created.append(BASE)
        ETC.mkdir(mode=0o700); created.append(ETC)
        shutil.copyfile(Path(__file__).with_name("agent.py"),BASE/"agent.py")
        os.chmod(BASE/"agent.py",0o644)
        run("openssl","req","-x509","-newkey","rsa:3072","-sha256","-nodes","-days","3650",
            "-subj","/CN=OZTA SMART Agent","-addext","subjectAltName=IP:"+ip,
            "-keyout",str(ETC/"agent.key"),"-out",str(ETC/"agent.crt"))
        cfg={"name":name,"bind":ip,"port":PORT,"interval":300,"token":secrets.token_hex(32),
             "host_id":secrets.token_hex(16),"cert":str(ETC/"agent.crt"),"key":str(ETC/"agent.key")}
        (ETC/"config.json").write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+"\n")
        for p in ETC.iterdir(): p.chmod(0o600)
        UNIT.write_text("""[Unit]
Description=OZTA SMART read-only disk monitoring
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
UMask=0077
ExecStart=/usr/bin/python3 -u /opt/ozta-smart-agent/agent.py
Restart=on-failure
RestartSec=15s
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=true
ProtectKernelTunables=true
ProtectControlGroups=true
RestrictSUIDSGID=true
Nice=10

[Install]
WantedBy=multi-user.target
""")
        created.append(UNIT); UNIT.chmod(0o644)
        run("systemctl","daemon-reload")
        run("systemctl","enable","--now",UNIT_NAME)
        import time; time.sleep(1)
        run("systemctl","is-active","--quiet",UNIT_NAME)
        print("OZTA SMART AGENT 0.2.1: ВСТАНОВЛЕНО")
        show()
    except BaseException:
        # Only paths created by this invocation are removed during rollback.
        if UNIT in created:
            subprocess.run(["systemctl","disable","--now",UNIT_NAME],check=False)
        for p in reversed(created):
            if p.is_dir(): shutil.rmtree(p)
            else: p.unlink(missing_ok=True)
        subprocess.run(["systemctl","daemon-reload"],check=False)
        raise
def main():
    p=argparse.ArgumentParser();p.add_argument("command",choices=["install","show"])
    a=p.parse_args(); root()
    if a.command=="install":install()
    else:show()
if __name__=="__main__":main()
