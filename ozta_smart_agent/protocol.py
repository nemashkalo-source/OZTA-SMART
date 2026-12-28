"""Versioned contract and severity logic, HA independent."""
import ipaddress
import math
import re
import time

class ProtocolError(Exception): pass

def clean_fingerprint(fp):
    normalized=re.sub(r"[:\s]", "", str(fp)).lower()
    if not re.fullmatch(r"[a-f0-9]{64}",normalized): raise ValueError("fingerprint")
    return normalized

def local_hostname(s):
    host=str(s).strip().lower()
    if not re.fullmatch(r"[a-z0-9]{1,32}-ozta-smart-agent",host):
        raise ValueError("local_hostname")
    return host

def private_ip(s):
    ip=ipaddress.ip_address(s)
    if ip.version!=4 or not ip.is_private or ip.is_multicast or ip.is_loopback or ip.is_unspecified or ip.is_reserved:
        raise ValueError("private_ip")
    return str(ip)

def validate_token(s):
    if not isinstance(s,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",s): raise ValueError("token")
    return s

def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

def valid_id(x):
    return isinstance(x,str) and re.fullmatch(r"[a-f0-9]{32}",x) is not None

MAX_EXTRA_METRICS=256
def extra_key(k):
    return isinstance(k,str) and len(k)<=200 and re.fullmatch(r"smart:(?:nvme|ata|scsi):[a-z0-9_]+(?::[a-z0-9_]+)*",k) is not None

def extra_label(k):
    # Translation is presentation only; any new name still passes through.
    names={
        "host_reads":"Команди читання","host_writes":"Команди запису",
        "controller_busy_time":"Час зайнятості контролера",
        "num_err_log_entries":"Записи журналу помилок",
        "warning_temp_time":"Час підвищеної температури",
        "critical_comp_time":"Час критичної температури",
        "temperature_sensors":"Датчик температури",
        "data_units_read":"Одиниці прочитаних даних (NVMe)",
        "data_units_written":"Одиниці записаних даних (NVMe)",
        "thermal_mgmt_temp1_transition_count":"Переходи терморегуляції 1",
        "thermal_mgmt_temp2_transition_count":"Переходи терморегуляції 2",
        "thermal_mgmt_temp1_total_time":"Час терморегуляції 1",
        "thermal_mgmt_temp2_total_time":"Час терморегуляції 2",
    }
    parts=k.split(":")[2:]
    if parts and parts[0]=="temperature_sensors" and len(parts)==2:
        return "Датчик температури "+parts[1]
    if parts and parts[0]=="statistics":
        return parts[-1].replace("_"," ")
    return " · ".join(names.get(p,p.replace("_"," ")) for p in parts)

def extra_unit(k):
    if k.startswith("smart:nvme:temperature_sensors:"):return " °C"
    if k in ("smart:nvme:controller_busy_time","smart:nvme:warning_temp_time","smart:nvme:critical_comp_time"):return " хв"
    return ""

def validate_snapshot(obj, max_age=10800, now=None):
    if not isinstance(obj,dict) or obj.get("protocol")!=1 or not valid_id(obj.get("host_id")):
        raise ProtocolError("protocol")
    if not finite(obj.get("generated_at")) or not finite(obj.get("interval")) or not 60<=obj["interval"]<=3600:
        raise ProtocolError("time")
    age=(time.time() if now is None else now)-obj["generated_at"]
    if age < -300 or age > min(max_age,max(900,obj["interval"]*3)):
        raise ProtocolError("stale")
    if not isinstance(obj.get("name"),str) or not isinstance(obj.get("os"),str) or not isinstance(obj.get("version"),str):
        raise ProtocolError("host")
    for key,limit in (("disks",64),("filesystems",128)):
        values=obj.get(key)
        if not isinstance(values,list) or len(values)>limit: raise ProtocolError("items")
        ids=set()
        for i in values:
            if not isinstance(i,dict) or not valid_id(i.get("id")) or i["id"] in ids: raise ProtocolError("id")
            ids.add(i["id"])
            if key=="disks":
                if not all(isinstance(i.get(k),str) for k in ("model","path","kind")) or i.get("read_status") not in ("ok","standby","unsupported","partial","unavailable"):
                    raise ProtocolError("disk")
                if not isinstance(i.get("metrics"),dict): raise ProtocolError("metrics")
                if sum(extra_key(k) for k in i["metrics"])>MAX_EXTRA_METRICS:raise ProtocolError("extra metrics")
                if i.get("smart_protocol","unknown") not in ("ATA","NVMe","SCSI","unknown"):raise ProtocolError("smart protocol")
                for k,v in i["metrics"].items():
                    if k=="smart_status":
                        if v not in ("passed","failed"): raise ProtocolError("smart")
                    elif extra_key(k):
                        if not finite(v) or not -(1<<127)<=v<(1<<128):raise ProtocolError("extra metric")
                    elif not finite(v) or v<0: raise ProtocolError("metric")
            else:
                if not all(isinstance(i.get(k),str) for k in ("mountpoint","device","fstype")): raise ProtocolError("filesystem")
                if not all(finite(i.get(k)) and i[k]>=0 for k in ("total_bytes","used_bytes","available_bytes","percent")) or i["percent"]>100:
                    raise ProtocolError("filesystem")
    return obj

def human(value):
    return f"{value:,}".replace(",", " ").replace(".", ",")

def severity(d, options):
    m=d["metrics"]; rs=d["read_status"]; critical=[]; warnings=[]
    if rs in ("standby","unavailable"): return "unknown", ["Накопичувач у режимі очікування." if rs=="standby" else "Не вдалося прочитати SMART."]
    if m.get("smart_status")=="failed": critical.append("Загальна перевірка SMART не пройдена.")
    checks={"reallocated_sector_count":"Перепризначені сектори",
            "current_pending_sector_count":"Нестабільні сектори",
            "reported_uncorrectable_errors":"Невиправні помилки",
            "offline_uncorrectable":"Невиправні сектори",
            "media_errors":"Помилки носія","critical_warning":"Критичний код NVMe"}
    for k,label in checks.items():
        if m.get(k,0)>0: critical.append(f"{label}: {human(m[k])}.")
    if "available_spare" in m and "available_spare_threshold" in m and m["available_spare"]<=m["available_spare_threshold"]:
        critical.append("Резерв NVMe досяг мінімального порога.")
    for k,label,threshold,eq in [
        ("temperature","Температура",options.get("temperature_warning",60),True),
        ("wear_leveling_count","Зношення",options.get("wear_warning",90),True),
        ("command_timeout","Тайм-аут команд",options.get("command_timeout_warning",100),False),
        ("reallocated_event_count","Події перепризначення",0,False),
        ("spin_retry_count","Повторні спроби розкручування",0,False)]:
        val=m.get(k)
        if val is not None and (val>=threshold if eq else val>threshold):
            unit=" °C" if k=="temperature" else "%" if k=="wear_leveling_count" else ""
            warnings.append(f"{label}: {human(val)}{unit} (поріг {human(threshold)}{unit}).")
    if rs=="partial":
        if not critical and not warnings: return "unknown",["Частина команд SMART не виконана: перевірка неповна."]
        warnings.append("Частина команд SMART не виконана: перевірка неповна.")
    if critical:return "yes",critical+warnings
    if warnings:return "maybe",warnings
    if rs=="unsupported":return "unsupported",["SMART не підтримується або не передає загальний стан."]
    if m.get("smart_status")=="passed" and rs=="ok":return "no",[]
    return "unknown",["Недостатньо даних для висновку."]
