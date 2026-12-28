#!/usr/bin/env python3
"""OZTA SMART: fixed, read-only hardware collector; no remote execution."""
import argparse
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import platform
import re
import secrets
import ssl
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

VERSION = "0.3.0"
PROTOCOL = 1
PORT = 9108
LOG = logging.getLogger("ozta-smart")
SMARTCTL = "/usr/sbin/smartctl"
METRICS = {5:"reallocated_sector_count", 187:"reported_uncorrectable_errors",
           188:"command_timeout", 196:"reallocated_event_count",
           197:"current_pending_sector_count", 198:"offline_uncorrectable",
           10:"spin_retry_count", 12:"power_cycle_count"}
ATA_KNOWN_NAMES={
    5:{"reallocated_sector_ct","reallocated_sector_count"},
    10:{"spin_retry_count"},12:{"power_cycle_count"},
    187:{"reported_uncorrect","reported_uncorrectable_errors","uncorrectable_error_cnt"},
    188:{"command_timeout"},196:{"reallocated_event_count"},
    197:{"current_pending_sector","current_pending_sector_count"},
    198:{"offline_uncorrectable"},
}
FS_TYPES = {"ext2","ext3","ext4","xfs","btrfs","zfs","vfat","exfat","ntfs","ntfs3","f2fs"}
DEVICE_RE = re.compile(r"/dev/[A-Za-z0-9_./-]+\Z")
TYPE_RE = re.compile(r"[A-Za-z0-9_,+.-]{1,80}\Z")

def integer(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > (1<<64)-1:
        return None
    return value

def string(value, limit=160):
    return str(value or "")[:limit]

def run_smart(args, timeout=18):
    """Never use a shell. No smartctl write/enable/test actions."""
    try:
        p = subprocess.run([SMARTCTL, *args], capture_output=True, timeout=timeout,
                           env={**os.environ,"LC_ALL":"C"}, check=False)
        if len(p.stdout)>8*1024*1024:
            raise ValueError("oversized SMART response")
        return json.loads(p.stdout), p.returncode
    except (OSError, subprocess.TimeoutExpired, ValueError, UnicodeDecodeError):
        return {}, 255

def io_diagnostic(info, rc):
    messages = " ".join(str(m.get("string", "")) for m in info.get("smartctl", {}).get("messages", []) if isinstance(m, dict)).lower()
    tags = []
    for terms, label in [
            (("permission denied", "operation not permitted", "access denied"), "відмова в доступі"),
            (("identity", "identify"), "помилка ідентифікації"),
            (("unsupported", "not supported", "unknown device type"), "не підтримується"),
            (("checksum",), "контрольна сума"),
            (("standby", "sleep"), "очікування"),
            (("error", "failed"), "помилка команди")]:
        if any(term in messages for term in terms): tags.append(label)
    return ",".join(tags) or ("тайм-аут/помилка JSON" if rc == 255 else "без уточнення")

def capability_status():
    try:
        cap = int(next(line.split()[1] for line in Path("/proc/self/status").read_text().splitlines()
                       if line.startswith("CapEff:")), 16)
        return f"SYS_RAWIO={'так' if cap & (1 << 17) else 'ні'}; SYS_ADMIN={'так' if cap & (1 << 21) else 'ні'}"
    except (OSError, ValueError, StopIteration, IndexError):
        return "ефективні дозволи невідомі"

def ata_attributes(j):
    result = []
    for row in (j.get("ata_smart_attributes", {}).get("table", []) or [])[:256]:
        if not isinstance(row, dict) or integer(row.get("id")) is None: continue
        raw = row.get("raw") or {}
        result.append({"id": row["id"], "name": string(row.get("name"), 100),
                       "value": integer(row.get("value")), "worst": integer(row.get("worst")),
                       "threshold": integer(row.get("thresh")),
                       "raw": string(raw.get("string"), 100) or integer(raw.get("value"))})
    return result

def read_os():
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="): return line.split("=",1)[1].strip('"')
    except OSError: pass
    return platform.system()

def stable_id(info, device, kind):
    # Hash identifiers rather than transmitting serial number or WWN.
    wwn=info.get("wwn")
    serial=info.get("serial_number")
    identity=json.dumps(wwn, sort_keys=True) if isinstance(wwn,dict) and wwn else str(serial or "")
    model=string(info.get("model_name") or info.get("model_number") or info.get("product"))
    return hashlib.sha256((kind+"|"+(model+"|"+identity if identity else device)).encode()).hexdigest()[:32]

def stat_rows(j):
    for page in j.get("ata_device_statistics",{}).get("pages",[]) or []:
        for row in page.get("table",[]) or []:
            flags=row.get("flags",{})
            if not isinstance(flags,dict) or flags.get("valid") is not False:
                yield str(row.get("name","")).lower(), integer(row.get("value"))

# Standard health-log fields already represented by common metrics.
NVME_COMMON={
    "temperature":"temperature","power_on_hours":"power_on_hours",
    "power_cycles":"power_cycle_count","percentage_used":"wear_leveling_count",
    "media_errors":"media_errors","critical_warning":"critical_warning",
    "available_spare":"available_spare","available_spare_threshold":"available_spare_threshold",
    "unsafe_shutdowns":"unsafe_shutdowns","data_units_written":"data_written_bytes",
    "data_units_read":"data_read_bytes",
}
MAX_EXTRA_METRICS=256

def smart_protocol(j,kind):
    p=str((j.get("device") or {}).get("protocol","")).upper()
    if isinstance(j.get("nvme_smart_health_information_log"),dict) or p=="NVME" or kind.startswith("nvme"):return "NVMe"
    if isinstance(j.get("ata_smart_attributes"),dict) or p=="ATA":return "ATA"
    if p=="SCSI" or kind=="scsi":return "SCSI"
    return "unknown"

def extra_metrics(j,m):
    """Discover numeric scalars in health/statistics logs without a model list.
    Keys preserve the original smartctl path; unknown semantics remain unknown.
    Not a dump of identity, credentials, individual error records, or log text.
    """
    found={}
    def emit(parts,value):
        if len(found)>=MAX_EXTRA_METRICS:return
        key="smart:"+":".join(parts)
        if len(key)>200 or not re.fullmatch(r"smart:(?:nvme|ata|scsi):[a-z0-9_]+(?::[a-z0-9_]+)*",key):return
        if type(value) is int and -(1<<127)<=value<(1<<128):found.setdefault(key,value)
        elif type(value) is float and -1e30<=value<=1e30:found.setdefault(key,value)
        elif type(value) is bool:found.setdefault(key,int(value))
    def walk(value,parts,depth=0):
        if len(found)>=MAX_EXTRA_METRICS or depth>6:return
        if isinstance(value,dict):
            for k,v in value.items():
                if isinstance(k,str) and re.fullmatch(r"[a-z0-9_]{1,80}",k):
                    if k in ("serial_number","wwn","token","password","secret","key","certificate"):continue
                    # smartctl can provide an exact decimal-string companion for big counters.
                    if k.endswith("_s") and k[:-2] in value and isinstance(v,str) and re.fullmatch(r"[0-9]{1,39}",v):
                        emit([*parts,k[:-2]],int(v))
                    elif not (k.endswith("_s") and k[:-2] in value and isinstance(v,str)):walk(v,[*parts,k],depth+1)
        elif isinstance(value,list):
            for i,v in enumerate(value[:32]):walk(v,[*parts,str(i+1)],depth+1)
        else:emit(parts,value)
    nv=j.get("nvme_smart_health_information_log") or {}
    if isinstance(nv,dict):
        for k,v in nv.items():
            if k in NVME_COMMON and NVME_COMMON[k] in m:continue
            if k.endswith("_s") and k[:-2] in NVME_COMMON and NVME_COMMON[k[:-2]] in m:continue
            # nsid is an identifier, not a health measurement.
            if k in ("nsid","serial_number","wwn","token","password","secret","key","certificate"):continue
            if re.fullmatch(r"[a-z0-9_]{1,80}",k):
                if k.endswith("_s") and k[:-2] in nv and isinstance(v,str) and re.fullmatch(r"[0-9]{1,39}",v):
                    emit(["nvme",k[:-2]],int(v))
                elif not (k.endswith("_s") and k[:-2] in nv and isinstance(v,str)):walk(v,["nvme",k])
    for page in (j.get("ata_device_statistics") or {}).get("pages",[]) or []:
        if not isinstance(page,dict):continue
        for row in page.get("table",[]) or []:
            if not isinstance(row,dict):continue
            flags=row.get("flags",{}) or {}
            if isinstance(flags,dict) and flags.get("valid") is False:continue
            name=re.sub(r"[^a-z0-9]+","_",str(row.get("name","")).lower()).strip("_")[:80]
            pn=page.get("number",page.get("page",0));offset=row.get("offset",row.get("id",0))
            if not name or type(pn) is not int or type(offset) is not int or min(pn,offset)<0:continue
            emit(["ata","statistics",str(pn),str(offset),name],row.get("value"))
    # SCSI/SAS publishes named health/error counters, not ATA attribute IDs.
    for k,v in j.items():
        if re.fullmatch(r"scsi_[a-z0-9_]{1,75}",k) and k not in ("scsi_serial_number","scsi_wwn","scsi_debug"):
            walk(v,["scsi",k])
    return found

def parse_disk(j, code, device, kind):
    m={}
    def setnum(key,val):
        n=integer(val)
        if n is not None: m[key]=n
    model=string(j.get("model_name") or j.get("model_number") or j.get("product") or device)
    capacity=integer(j.get("user_capacity",{}).get("bytes"))
    block=integer(j.get("logical_block_size"))
    if capacity is not None: m["capacity_bytes"]=capacity
    rot=integer(j.get("rotation_rate"))
    protocol=j.get("device",{}).get("protocol","")
    detected_protocol=smart_protocol(j,kind)
    media="nvme" if detected_protocol=="NVMe" else "ssd" if rot==0 else "hdd" if rot else "unknown"
    power=string(j.get("power_mode")).lower()
    messages=j.get("smartctl",{}).get("messages",[]) or []
    sleeping=code==3 and ("standby" in power or "sleep" in power or
              any("standby" in str(msg.get("string","")).lower() or "sleep" in str(msg.get("string","")).lower() for msg in messages))
    if sleeping:
        state="standby"
    elif not j or code<0 or code & 3:
        state="unavailable"
    elif code & 4:
        # A failed SMART command must never be interpreted as a healthy disk.
        state="partial"
    elif isinstance(j.get("smart_status",{}).get("passed"),bool):
        state="ok"
    else:
        state="unsupported"
    passed=j.get("smart_status",{}).get("passed")
    if isinstance(passed,bool) and state not in ("standby","unavailable"):
        m["smart_status"]="passed" if passed else "failed"
    elif code!=255 and code>=0 and code & 8 and state not in ("standby","unavailable"): m["smart_status"]="failed"
    temp=j.get("temperature",{}).get("current")
    # Generic SCSI replies sometimes supply zero when no usable sensor was read.
    if temp!=0 or state=="ok": setnum("temperature",temp)
    setnum("power_on_hours",j.get("power_on_time",{}).get("hours"))
    setnum("power_cycle_count",j.get("power_cycle_count"))
    for row in j.get("ata_smart_attributes",{}).get("table",[]) or []:
        aid=row.get("id")
        name=str(row.get("name","")).lower()
        key=METRICS.get(aid) if name in ATA_KNOWN_NAMES.get(aid,set()) else None
        raw=integer(row.get("raw",{}).get("value"))
        # Packed RAW counters require a verified interpretation; do not fabricate
        # a count or alarm for a newly encountered vendor encoding.
        if key and raw is not None:
            if aid in (188,196) and raw>65535:
                # Preserve the existing explicit Seagate decoding downstream.
                if model.strip().upper() in ("ST9500325AS","ST9500325ASG"):setnum(key,raw)
            else:setnum(key,raw)
        # PM851 uses 512-byte logical block counters, not GiB or NAND writes.
        # Do not infer units or wear percentages for arbitrary vendor attributes.
        if re.search(r"(?i)\bSamsung\s+SSD\s+PM851\b",model) and block==512:
            n=integer(row.get("raw",{}).get("value"))
            name=str(row.get("name","")).lower()
            if n is not None:
                if row.get("id")==241 and name=="total_lbas_written": m["data_written_bytes"]=n*512
                if row.get("id")==242 and name=="total_lbas_read": m["data_read_bytes"]=n*512
    nv=j.get("nvme_smart_health_information_log",{}) or {}
    for key,out in [("temperature","temperature"),("power_on_hours","power_on_hours"),
                    ("power_cycles","power_cycle_count"),("percentage_used","wear_leveling_count"),
                    ("media_errors","media_errors"),("critical_warning","critical_warning"),
                    ("available_spare","available_spare"),("available_spare_threshold","available_spare_threshold"),
                    ("unsafe_shutdowns","unsafe_shutdowns")]:
        setnum(out,nv.get(key))
    for key,out in [("data_units_written","data_written_bytes"),("data_units_read","data_read_bytes")]:
        n=integer(nv.get(key))
        if n is not None: m[out]=n*512000
    for name,n in stat_rows(j):
        if n is None: continue
        if "percentage used endurance indicator" in name: m.setdefault("wear_leveling_count",n)
        if "reallocated logical sectors" in name: m.setdefault("reallocated_sector_count",n)
        if "reported uncorrectable errors" in name: m.setdefault("reported_uncorrectable_errors",n)
        if block and ("logical sectors written" in name or "logical sectors read" in name):
            m["data_written_bytes" if "written" in name else "data_read_bytes"]=n*block
    if state in ("standby","unavailable"): m={}
    else: m.update(extra_metrics(j,m))
    return {"id":stable_id(j,device,kind),"path":device,"model":model,"kind":media,
            "read_status":state,"smart_protocol":detected_protocol,"metrics":m,
            "attributes":ata_attributes(j) if state not in ("standby","unavailable") else []}

def unescape_mount(s):
    return re.sub(r"\\([0-7]{3})",lambda m:chr(int(m.group(1),8)),s)

def filesystems(local=False):
    """Only local filesystem types; no remote network mounts or container overlays."""
    result=[]
    try: lines=Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError: return result
    for line in lines:
        try:
            a,b=line.split(" - ",1)
            fs,source,*_=b.split()
            mp=unescape_mount(a.split()[4]); source=unescape_mount(source)
            if fs not in FS_TYPES or mp.startswith(("/var/lib/docker/","/var/lib/containers/")): continue
            # HAOS: monitor the actual backing filesystem of the app's /data
            # bind mount, never container overlay or inferred host root.
            if local and mp!="/data": continue
            if len(result)>=128: break
            v=os.statvfs(mp)
            total=v.f_blocks*v.f_frsize; used=max(0,total-v.f_bfree*v.f_frsize); avail=max(0,v.f_bavail*v.f_frsize)
            if total<=0: continue
            ident=hashlib.sha256((mp+"|"+source).encode()).hexdigest()[:32]
            result.append({"id":ident,"mountpoint":mp[:512],"device":source[:256],"fstype":fs,
                           "total_bytes":total,"used_bytes":used,"available_bytes":avail,
                           "percent":round(100*used/total,1)})
        except (ValueError,IndexError,OSError): continue
    return result

def nonrotating(path):
    """Return True only when the kernel identifies a nonrotating block device."""
    if not re.fullmatch(r"/dev/(?:sd[a-z]+|nvme[0-9]+n[0-9]+)",path):
        return False
    try:
        return (Path("/sys/class/block")/Path(path).name/"queue/rotational").read_text().strip()=="0"
    except (OSError,UnicodeError):
        return False

def read_device(path, detected_type, protocol="", preferred=None, active_read=False, diagnostics=None):
    """Read-only SMART, use bounded retries when discovery gives a generic SCSI type."""
    modes=[preferred or detected_type, detected_type]
    fallback=(re.fullmatch(r"/dev/sd[a-z]+",path) is not None and
              detected_type in ("auto","scsi","ata","sat","sat,12","sat,16"))
    if fallback:
        # For a nonrotating direct SATA path the unopened scan may report
        # generic SCSI even though the kernel supports SAT pass-through.
        if active_read and detected_type in ("scsi","auto") and not preferred:
            modes.insert(0,"sat")
        modes.extend(("auto","sat","ata","sat,12","sat,16"))
    candidates=[]; attempted=set()
    def merit(d):
        m=d["metrics"]
        return (d["read_status"] in ("ok","partial"), d["model"]!=path,
                "smart_status" in m, d["read_status"]=="ok", len(m))
    for mode in modes:
        if mode in attempted: continue
        attempted.add(mode)
        args=["-a","-j","-d",mode]
        # Avoid waking ATA/SAT HDDs where the device supports the power check.
        # SCSI and NVMe have their own command sets.
        if not active_read and mode not in ("scsi","nvme") and not mode.startswith("nvme,") and protocol!="NVMe":
            args+=["-n","standby,3"]
        info,rc=run_smart([*args,path])
        if not isinstance(info,dict): info={}
        if diagnostics is not None: diagnostics.append((mode,rc,io_diagnostic(info,rc)))
        # Use the detected type for identity, regardless of fallback mode.
        d=parse_disk(info,rc,path,detected_type)
        if d["read_status"]=="standby":
            return d,info,mode,rc
        candidates.append((d,info,mode,rc))
        if d["read_status"]=="ok" and d["model"]!=path:
            break
        if not fallback: break
    best=max(candidates,key=lambda c:merit(c[0]))
    d,info,mode,rc=best
    if (d["read_status"]=="ok" and str(info.get("device",{}).get("protocol","")).upper()=="ATA"
            and not info.get("ata_device_statistics")):
        optional_args=["-j","-d",mode,"-l","devstat"]
        if not active_read and mode not in ("scsi","nvme"):optional_args+=["-n","standby,3"]
        extra,extra_rc=run_smart([*optional_args,path],timeout=8)
        if isinstance(extra,dict) and extra_rc==0 and isinstance(extra.get("ata_device_statistics"),dict):
            info={**info,"ata_device_statistics":extra["ata_device_statistics"]}
            d=parse_disk(info,rc,path,detected_type)
    # Never lose a SMART failure observed during the same discovery/read cycle.
    if any(x[0]["metrics"].get("smart_status")=="failed" for x in candidates):
        if d["read_status"] in ("ok","partial"): d["metrics"]["smart_status"]="failed"
    return d,info,mode,rc

class Collector:
    def __init__(self, config, history=None):
        self.history=history
        self.config=config; self.lock=threading.Lock(); self.snapshot=None; self.previous={}
        self.host_id=config["host_id"]; self.interval=config.get("interval",300); self.preferred={}; self.last_diagnostics={}; self.panel_state=None
    def scan(self):
        j,code=run_smart(["--scan","-j"],30)
        if code!=0 or not isinstance(j,dict):
            raise RuntimeError("smartctl discovery failed")
        detected=j.get("devices",[])
        if not isinstance(detected,list): raise RuntimeError("invalid device list")
        disks=[]; seen=set(); next_previous={}
        for spec in detected[:64]:
            if not isinstance(spec,dict): continue
            path=spec.get("name",""); kind=spec.get("type","")
            if (not isinstance(path,str) or not DEVICE_RE.fullmatch(path) or ".." in path.split("/")
                or not isinstance(kind,str) or not TYPE_RE.fullmatch(kind)
                or (path,kind) in seen): continue
            seen.add((path,kind))
            active_read=nonrotating(path) or path in self.config.get("active_read_devices",[])
            attempts=[]
            d,info,mode,rc=read_device(path,kind,spec.get("protocol",""),self.preferred.get((path,kind)),active_read,attempts)
            disk=d
            if disk["read_status"]=="ok":
                self.preferred[(path,kind)]=mode
            diag=(kind,mode,rc,disk["model"],disk["read_status"],len(disk["metrics"]), "без перевірки очікування" if active_read else "звичайний режим")
            if self.last_diagnostics.get((path,kind))!=diag:
                LOG.info("SMART %s: тип %s → %s; код %d; модель %s; стан %s; показників %d; %s",path,*diag)
                if disk["read_status"] not in ("ok","standby"):
                    LOG.warning("SMART %s — спроби: %s",path,"; ".join(f"{m}: {rc} ({why})" for m,rc,why in attempts))
                self.last_diagnostics[(path,kind)]=diag
            old=self.previous.get((path,kind))
            if old and disk["read_status"] in ("standby","unavailable") and not info.get("serial_number"):
                disk.update({"id":old["id"],"model":old["model"],"kind":old["kind"],"smart_protocol":old.get("smart_protocol","unknown")})
            next_previous[(path,kind)]=disk
            disks.append(disk)
        # If controllers present duplicate hardware identifiers, keep one device per ID.
        by_id={}
        for d in disks:
            if d["id"] not in by_id or by_id[d["id"]]["read_status"]!="ok": by_id[d["id"]]=d
        self.previous=next_previous
        return {"protocol":PROTOCOL,"version":VERSION,"host_id":self.host_id,
                "name":self.config["name"],"os":"Home Assistant OS" if self.config.get("local") else read_os(),
                "generated_at":int(time.time()),"interval":self.interval,
                "disks":list(by_id.values()),"filesystems":filesystems(local=self.config.get("local",False))}
    def loop(self):
        while True:
            try:
                snap=self.scan()
                with self.lock: self.snapshot=snap
                if self.history:
                    state=self.get_panel_state()
                    self.history.record(snap,snap["name"],state[1]["local_options"] if state else {})
                LOG.info("Оновлено: %d накопичувачів, %d файлових систем",len(snap["disks"]),len(snap["filesystems"]))
            except Exception:
                LOG.warning("Не вдалося оновити SMART; попередні дані не вважаються актуальними.")
                with self.lock: self.snapshot=None
            time.sleep(self.interval)
    def get(self):
        with self.lock: return self.snapshot
    def set_panel_state(self,state):
        with self.lock: self.panel_state=(time.time(),state)
        if self.history:
            for h in state["hosts"]:
                if h["online"]:
                    self.history.record(h["snapshot"],h["name"],h["options"])
    def get_panel_state(self):
        with self.lock:return self.panel_state

class Server(HTTPServer):
    allow_reuse_address=True
    def __init__(self, addr, collector, cfg, ctx=None):
        self.collector=collector; self.cfg=cfg; self.ctx=ctx
        super().__init__(addr, Handler)
    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(5)
        if self.ctx:
            try: sock=self.ctx.wrap_socket(sock,server_side=True)
            except (ssl.SSLError,OSError):
                sock.close(); raise
        return sock,addr

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="OZTA-SMART"
    sys_version=""
    def log_message(self,*args): pass
    def respond(self,code,body):
        data=json.dumps(body,ensure_ascii=False,separators=(",",":")).encode()
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(data)))
        self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path!="/v1/snapshot":
            self.respond(404,{"error":"not_found"}); return
        sent=self.headers.get("Authorization","")
        if not hmac.compare_digest(sent.encode(),"Bearer ".encode()+self.server.cfg["token"].encode()):
            self.respond(401,{"error":"unauthorized"}); return
        snap=self.server.collector.get()
        if snap is None or time.time()-snap["generated_at"]>max(900,3*snap["interval"]):
            self.respond(503,{"error":"data_not_ready"}); return
        self.respond(200,snap)
    def do_POST(self):
        # Only internal HAOS agent accepts a strictly bounded display payload.
        # Remote Linux agents stay entirely read-only.
        if not self.server.cfg.get("local") or self.path!="/v1/panel-state":
            return self.respond(405,{"error":"read_only"})
        sent=self.headers.get("Authorization","")
        if not hmac.compare_digest(sent.encode(),("Bearer "+self.server.cfg["token"]).encode()):
            return self.respond(401,{"error":"unauthorized"})
        from panel_data import validate_panel,MAX_BYTES
        from protocol import ProtocolError
        try:
            if self.headers.get("Transfer-Encoding") or self.headers.get_content_type()!="application/json":
                raise ValueError("content type")
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=MAX_BYTES:raise ValueError("size")
            body=self.rfile.read(n)
            if len(body)!=n:raise ValueError("truncated")
            state=validate_panel(json.loads(body),self.server.cfg["host_id"])
        except (ValueError,TypeError,KeyError,ProtocolError,OSError,RecursionError,OverflowError):
            return self.respond(400,{"error":"invalid_panel_data"})
        self.server.collector.set_panel_state(state)
        return self.respond(200,{"ok":True})
    def reject(self):return self.respond(405,{"error":"read_only"})
    do_PUT=reject; do_DELETE=reject; do_PATCH=reject

def discover_local(cfg, collector):
    """Publish credentials to the authenticated Supervisor, not to LAN/logs."""
    import urllib.request
    token=os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        LOG.warning("Supervisor недоступний; автовиявлення не виконано.")
        return
    host=socket.gethostname()
    if not re.fullmatch(r"[a-z0-9]{1,32}-ozta-smart-agent",host):
        LOG.warning("Невідома внутрішня адреса для автовиявлення.")
        return
    body=json.dumps({"service":"ozta_smart","config":{
        "host":host,"token":cfg["token"],"host_id":cfg["host_id"],"name":cfg["name"]}}).encode()
    # Discovery is stored by Supervisor. Poll only until a first snapshot exists.
    for _ in range(120):
        if collector.get() is not None:
            break
        time.sleep(5)
    for _ in range(12):
        try:
            req=urllib.request.Request("http://supervisor/discovery",data=body,
                headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req,timeout=8) as r:
                if json.load(r).get("result")=="ok":
                    LOG.info("OZTA SMART: повідомлення автовиявлення передано Supervisor.")
                    return
        except (OSError,ValueError):
            pass
        time.sleep(30)
    LOG.warning("Автовиявлення не підтверджено. Перезапустіть застосунок після встановлення інтеграції.")

def get_local_token(options, data_dir=Path("/data")):
    configured=options.get("token","")
    path=data_dir/"access-token"
    # Explicit user token remains authoritative; remember it for future empty options.
    if configured:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",configured):
            raise ValueError("Некоректний токен.")
        token=configured
    elif path.exists():
        return path.read_text().strip()
    else:
        token=secrets.token_hex(32)
    if not path.exists() or path.read_text().strip()!=token:
        import tempfile
        fd,tmp=tempfile.mkstemp(prefix=".token-",dir=data_dir)
        try:
            with os.fdopen(fd,"w") as f:f.write(token);f.flush();os.fsync(f.fileno())
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
    return token

def local_config():
    options=json.loads(Path("/data/options.json").read_text())
    identity=Path("/data/host-id")
    if not identity.exists():
        identity.write_text(secrets.token_hex(16)); identity.chmod(0o600)
    return {"local":True,"bind":"0.0.0.0","port":PORT,"token":get_local_token(options),
            "interval":options.get("interval",300),"history_days":options.get("history_days",365),"name":"HAOS","host_id":identity.read_text().strip(),
            "active_read_devices": [x.strip() for x in (options.get("active_read_devices") or "").split(",") if x.strip()]}

def validate(cfg):
    token=cfg.get("token","")
    if not isinstance(token,str) or len(token)<32 or len(token)>128 or not re.fullmatch(r"[A-Za-z0-9_-]+",token):
        raise ValueError("Токен: 32–128 символів A-Z, a-z, 0-9, _ або -.")
    if not re.fullmatch(r"[a-f0-9]{32}",cfg.get("host_id","")): raise ValueError("Неправильний ID агента")
    if not 60<=cfg.get("interval",0)<=3600: raise ValueError("Інтервал: 60–3600 секунд")
    active=cfg.get("active_read_devices",[])
    if not isinstance(active,list) or len(active)>16 or not all(isinstance(x,str) and re.fullmatch(r"/dev/sd[a-z]+",x) for x in active):
        raise ValueError("Пристрої активного зчитування: /dev/sda, /dev/sdb тощо.")
    if not cfg.get("local"):
        ip=ipaddress.ip_address(cfg["bind"])
        if ip.version!=4 or not ip.is_private or ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_reserved:
            raise ValueError("Потрібна приватна IPv4-адреса LAN.")
        if not cfg.get("cert") or not cfg.get("key"): raise ValueError("TLS обов’язковий для LAN.")
    return cfg

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",default="/etc/ozta-smart-agent/config.json")
    parser.add_argument("--local",action="store_true")
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    cfg=validate(local_config() if args.local else json.loads(Path(args.config).read_text()))
    ctx=None
    if not cfg.get("local"):
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.minimum_version=ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cfg["cert"],cfg["key"])
    history=None
    if cfg.get("local"):
        from history import HistoryStore
        try:
            history=HistoryStore("/data/ozta-smart-history.sqlite3",cfg.get("history_days",365))
            LOG.info("Історія SMART: %s днів",history.days)
        except Exception as exc:
            LOG.error("Сховище історії недоступне: %s",type(exc).__name__)
    collector=Collector(cfg,history)
    server=Server((cfg["bind"],cfg["port"]),collector,cfg,ctx)
    if cfg.get("local"):
        from panel import start_panel
        LOG.info("Внутрішня адреса HAOS: %s",socket.gethostname())
        LOG.info("Доступ до обладнання: %s",capability_status())
        start_panel(collector, VERSION)
        LOG.info("Вебінтерфейс HA Ingress: порт 8099")
    threading.Thread(target=collector.loop,daemon=True).start()
    if cfg.get("local"):threading.Thread(target=discover_local,args=(cfg,collector),daemon=True).start()
    LOG.info("OZTA SMART %s: порт %d, інтервал %d с; лише читання",VERSION,cfg["port"],cfg["interval"])
    server.serve_forever(poll_interval=1)

if __name__=="__main__": main()
