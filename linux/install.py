#!/usr/bin/env python3
"""Install a separate Linux monitoring service; never modify other services."""
import argparse, socket, hashlib, ipaddress, json, os, re, secrets, shutil, ssl, subprocess, sys, tempfile, time, stat, urllib.request, urllib.error
from pathlib import Path

BASE=Path("/opt/ozta-smart-agent"); ETC=Path("/etc/ozta-smart-agent")
UNIT=Path("/etc/systemd/system/ozta-smart-agent.service")
UNIT_NAME=UNIT.name
PORT=9108
VERSION='0.3.0'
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
def install(quick_ip=None, pairing_key=None):
    for cmd in ("smartctl","openssl","systemctl","ip"):
        if not shutil.which(cmd): raise SystemExit("Відсутня команда "+cmd+". Встановіть потрібні пакети, далі повторіть.")
    if any(p.exists() or p.is_symlink() for p in (BASE,ETC,UNIT)):
        raise SystemExit("Знайдено існуючий OZTA SMART. Нічого не змінено.")
    if shutil.which("smartctl")!="/usr/sbin/smartctl" and not Path("/usr/sbin/smartctl").is_file():
        raise SystemExit("Очікується /usr/sbin/smartctl (Debian/Ubuntu).")
    ip_data=json.loads(subprocess.check_output(["ip","-j","-4","addr","show"],text=True))
    addresses=[a["local"] for iface in ip_data for a in iface.get("addr_info",[]) if a.get("scope")=="global"]
    print("Адреси машини:",", ".join(addresses))
    name=socket.gethostname()[:80] if quick_ip else input("Назва машини (наприклад OMV або SERVER): ").strip()
    ip=quick_ip or input("IPv4 цієї машини для HA: ").strip()
    address=ipaddress.ip_address(ip)
    if not name or len(name)>80 or any(ord(c)<32 for c in name): raise SystemExit("Некоректна назва")
    if ip not in addresses or address.version!=4 or not address.is_private or address.is_loopback or address.is_reserved or address.is_multicast:
        raise SystemExit("Оберіть наявну приватну адресу LAN.")
    import socket
    with socket.socket() as s:
        try:s.bind((ip,PORT))
        except OSError: raise SystemExit("Порт зайнятий. Нічого не змінено.")
    print(f"Створити тільки службу {UNIT_NAME}, {ip}:{PORT}? SMART Sniffer не змінюється.")
    if not quick_ip and input("Введіть YES: ").strip()!="YES": raise SystemExit("Скасовано.")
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
        if pairing_key:
            cfg.update(pairing_key=pairing_key,pairing_until=int(time.time())+900)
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
        time.sleep(1)
        run("systemctl","is-active","--quiet",UNIT_NAME)
        if not check_service_snapshot(cfg,VERSION):
            raise RuntimeError("Агент не повернув знімок SMART")
        print("OZTA SMART AGENT 0.3.0: ВСТАНОВЛЕНО")
        if pairing_key:
            print("Поверніться до HA та натисніть Продовжити (15 хвилин).")
        else:show()
    except BaseException:
        # Only paths created by this invocation are removed during rollback.
        if UNIT in created:
            subprocess.run(["systemctl","disable","--now",UNIT_NAME],check=False)
        for p in reversed(created):
            if p.is_dir(): shutil.rmtree(p)
            else: p.unlink(missing_ok=True)
        subprocess.run(["systemctl","daemon-reload"],check=False)
        raise
def safe_regular(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o022:
        raise SystemExit("Небезпечний файл: "+str(path))

def safe_directory(path):
    st=path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o022:
        raise SystemExit("Небезпечний каталог: "+str(path))

def check_service_snapshot(cfg, expected, timeout=100):
    """Validate real authenticated TLS endpoint; never print the token."""
    context=ssl.create_default_context(cafile=cfg["cert"])
    url=f'https://{cfg["bind"]}:{cfg["port"]}/v1/snapshot'
    req=urllib.request.Request(url,headers={"Authorization":"Bearer "+cfg["token"]})
    # LAN-only direct connection, not a proxy inherited from environment.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=context))
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        try:
            with opener.open(req,timeout=4) as r:
                raw=r.read(2*1024*1024+1)
            if len(raw)<=2*1024*1024:
                snap=json.loads(raw)
                if snap.get("version")==expected and snap.get("host_id")==cfg["host_id"] and snap.get("protocol")==1:
                    return True
        except (OSError,ValueError,urllib.error.URLError):
            pass
        time.sleep(2)
    return False

def install_atomic(target, data):
    fd, name=tempfile.mkstemp(prefix=".agent-",dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.chmod(name,0o644)
        os.replace(name,target)
    finally:
        if os.path.exists(name):os.unlink(name)

def upgrade(confirmed=False):
    # Only replace our own source file. Keep systemd, config, ID, certificate,
    # token, install directory and all unrelated services intact.
    oldfile=BASE/"agent.py"
    config=ETC/"config.json"
    for directory in (BASE,ETC):safe_directory(directory)
    for path in (oldfile,config,UNIT):safe_regular(path)
    expected_exec="ExecStart=/usr/bin/python3 -u /opt/ozta-smart-agent/agent.py"
    if expected_exec not in UNIT.read_text().splitlines():raise SystemExit("Неочікувана конфігурація служби; зупинено.")
    cfg=json.loads(config.read_text())
    for key in ("cert","key"):
        if Path(cfg[key]).parent!=ETC:raise SystemExit("Неочікуваний шлях TLS.")
        safe_regular(Path(cfg[key]))
    old=oldfile.read_bytes();new=Path(__file__).with_name("agent.py").read_bytes()
    oldver=re.search(rb'^VERSION = "([0-9.]+)"$',old,re.M)
    if not oldver or oldver.group(1) not in (b"0.2.1",b"0.2.2",b"0.2.3",b"0.2.4",b"0.2.9",b"0.3.0"):
        raise SystemExit("Непідтримувана версія; нічого не змінено.")
    if not re.search(rb'^VERSION = "0.3.0"$',new,re.M):raise SystemExit("Неправильний пакет.")
    if old==new:print("OZTA SMART AGENT 0.3.0: вже встановлено");return
    if oldver.group(1)==b"0.3.0":raise SystemExit("Інша збірка цієї версії; нічого не змінено.")
    compile(new,str(oldfile),"exec")
    backup=BASE/("agent.py.before-"+oldver.group(1).decode())
    if backup.exists() or backup.is_symlink():
        safe_regular(backup)
        if backup.read_bytes()!=old:raise SystemExit("Інша резервна копія існує; нічого не змінено.")
    print("Оновлення лише OZTA SMART Agent. Токен, TLS, адреса, порт та інші служби без змін.")
    if not confirmed and input("Введіть YES: ").strip()!="YES":raise SystemExit("Скасовано.")
    if not backup.exists():
        fd=os.open(backup,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(old);f.flush();os.fsync(f.fileno())
    try:
        install_atomic(oldfile,new)
        run("systemctl","restart",UNIT_NAME)
        if not check_service_snapshot(cfg,VERSION):
            raise RuntimeError("Нова версія не повернула актуальний знімок")
    except BaseException:
        install_atomic(oldfile,old)
        run("systemctl","restart",UNIT_NAME)
        # Restore the prior running service, preserve backup for diagnosis.
        raise SystemExit("Оновлення не підтверджено, попередній код повернуто. Перевірте журнал служби.")
    print("OZTA SMART AGENT 0.3.0: ОНОВЛЕНО; API OK. Конфігурація збережена.")

def atomic_config(cfg,path):
    fd,name=tempfile.mkstemp(prefix=".config-",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(cfg,f,ensure_ascii=False,indent=2);f.write("\n");f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def quick(ip,pairing_key):
    if not re.fullmatch(r"[a-f0-9]{64}",pairing_key or ""):
        raise SystemExit("Некоректний тимчасовий код. Сформуйте команду в HA.")
    try:address=ipaddress.ip_address(ip)
    except ValueError:raise SystemExit("Некоректна IP-адреса.")
    if address.version!=4 or not any(address in ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
        raise SystemExit("Потрібна приватна IPv4-адреса LAN.")
    if not shutil.which("systemctl"):raise SystemExit("Потрібен Linux із systemd.")
    existing=any(p.exists() or p.is_symlink() for p in (BASE,ETC,UNIT))
    if existing:
        for directory in (BASE,ETC):safe_directory(directory)
        path=ETC/"config.json";safe_regular(path);safe_regular(UNIT)
        cfg=json.loads(path.read_text())
        if cfg.get("bind")!=ip or cfg.get("port")!=PORT:
            raise SystemExit("Наявна служба має іншу адресу/порт; використайте ручне підключення.")
        upgrade(confirmed=True)
        previous=dict(cfg)
        cfg.update(pairing_key=pairing_key,pairing_until=int(time.time())+900)
        try:
            atomic_config(cfg,path)
            run("systemctl","restart",UNIT_NAME)
            if not check_service_snapshot(cfg,VERSION):
                raise RuntimeError("Знімок не отримано")
        except BaseException:
            atomic_config(previous,path);run("systemctl","restart",UNIT_NAME)
            raise
        print("Поверніться до HA та натисніть Продовжити (15 хвилин).")
        return
    packages={"smartctl":"smartmontools","openssl":"openssl","ip":"iproute2"}
    missing=[pkg for cmd,pkg in packages.items() if not shutil.which(cmd)]
    if missing:
        if not shutil.which("apt-get"):raise SystemExit("Встановіть залежності: "+", ".join(missing))
        print("Встановлення відсутніх пакетів:",", ".join(missing))
        run("apt-get","update")
        run("apt-get","install","-y","--no-install-recommends",*missing)
    install(ip,pairing_key)

def main():
    p=argparse.ArgumentParser();p.add_argument("command",choices=["install","show","upgrade","quick"])
    p.add_argument("--ip");p.add_argument("--pair-stdin",action="store_true")
    a=p.parse_args(); root()
    if a.command=="install":install()
    elif a.command=="upgrade":upgrade()
    elif a.command=="quick":
        if not a.pair_stdin:raise SystemExit("Сформуйте команду в HA.")
        quick(a.ip,sys.stdin.readline(129).strip())
    else:show()
if __name__=="__main__":main()
