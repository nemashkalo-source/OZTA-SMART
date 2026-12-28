"""Interpret named ATA values conservatively; preserve all original attribute rows."""
import re

def uint(value):
    return value if type(value) is int and 0<=value<2**64 else None

def raw_number(row):
    value=row.get("raw")
    if type(value) is int: return uint(value)
    if isinstance(value,str) and re.fullmatch(r"[0-9]{1,20}",value.strip()):
        return uint(int(value))
    return None

def normalize_disk(d):
    m=dict(d["metrics"])
    if d["read_status"] in ("standby","unavailable"): return {**d,"metrics":m}
    model=d["model"]
    # ST9500325AS verified on user's drive: 16-bit subfields, not a raw 48-bit count.
    # Keep the complete RAW row in detailed SMART, including the other words.
    if model.strip().upper() in ("ST9500325AS","ST9500325ASG"):
        for key in ("command_timeout","reallocated_event_count","reallocated_sector_count"):
            value=uint(m.get(key))
            if value is not None and value>65535:
                m[key]=value & 0xffff
    # Only exact model family and explicit database attribute names.
    if re.fullmatch(r"SK hynix SC311 SATA \d+GB",model,re.I):
        for a in d.get("attributes",[]):
            if not isinstance(a,dict):continue
            name=str(a.get("name","")).lower()
            n=raw_number(a)
            if a.get("id")==241 and name=="total_writes_gb" and n is not None:
                m.setdefault("data_written_bytes",n*10**9)
            if a.get("id")==242 and name=="total_reads_gb" and n is not None:
                m.setdefault("data_read_bytes",n*10**9)
            # Do not infer the wear percentage from arbitrary normalized attributes.
            # Only a coherent, explicitly named life-left percentage is accepted.
            if (a.get("id") in (201,231) and name in ("percent_lifetime_remain","ssd_life_left")
                and n is not None and n==a.get("value") and 0<=n<=100):
                m.setdefault("wear_leveling_count",100-n)
    # A physically implausible transfer total is not a valid measurement.
    # Preserve RAW unchanged; don't apply a guessed divisor to the real SC311.
    hours=m.get("power_on_hours")
    if isinstance(hours,(int,float)) and hours>0:
        for k in ("data_written_bytes","data_read_bytes"):
            v=m.get(k)
            if isinstance(v,(int,float)) and v>hours*3600*10**10:
                m.pop(k)
    if m.get("temperature")==0 and d["read_status"]!="ok": m.pop("temperature") # incomplete generic response
    return {**d,"metrics":m}

def normalize_snapshot(data):
    return {**data,"disks":[normalize_disk(d) for d in data["disks"]]}

def filesystem_disk(fs,disks):
    source=fs.get("device","")
    matches=[]
    for d in disks:
        path=d["path"]
        if source==path:
            matches.append(d)
        elif re.fullmatch(r"/dev/sd[a-z]+",path) and re.fullmatch(re.escape(path)+r"[0-9]+",source):
            matches.append(d)
        elif re.fullmatch(r"/dev/(?:nvme[0-9]+n[0-9]+|mmcblk[0-9]+)",path) and re.fullmatch(re.escape(path)+r"p[0-9]+",source):
            matches.append(d)
        elif re.fullmatch(r"/dev/nvme[0-9]+",path) and re.fullmatch(re.escape(path)+r"n[0-9]+(?:p[0-9]+)?",source):
            matches.append(d)
    return matches[0] if len(matches)==1 else None

def distinct_filesystems(items):
    # Duplicate device + same filesystem type and sizes typically denotes a bind
    # mount (e.g. /var/tmp shares /). Keep one primary mount and its aliases.
    groups={}
    for f in sorted(items,key=lambda x:(len(x["mountpoint"]),x["mountpoint"])):
        key=(f["device"],f["fstype"],f["total_bytes"])
        if f["fstype"] in ("btrfs","zfs"):key+=(f["mountpoint"],)
        if key in groups:groups[key]["aliases"].append(f["mountpoint"])
        else:groups[key]={**f,"aliases":[]}
    return list(groups.values())

# Attribute-to-metric correspondence follows the collector's ATA IDs.
# Other temperature or vendor-specific counters retain their own RAW/normalized history.
ATA_METRIC_IDS={5:"reallocated_sector_count",10:"spin_retry_count",12:"power_cycle_count",
                187:"reported_uncorrectable_errors",188:"command_timeout",
                196:"reallocated_event_count",197:"current_pending_sector_count",
                198:"offline_uncorrectable"}
ATA_KNOWN_NAMES={
    5:{"reallocated_sector_ct","reallocated_sector_count"},
    10:{"spin_retry_count"},12:{"power_cycle_count"},
    187:{"reported_uncorrect","reported_uncorrectable_errors","uncorrectable_error_cnt"},
    188:{"command_timeout"},196:{"reallocated_event_count"},
    197:{"current_pending_sector","current_pending_sector_count"},
    198:{"offline_uncorrectable"},
}
def attribute_metric(metrics,a):
    name=str(a.get("name","")).lower()
    key=ATA_METRIC_IDS.get(a.get("id")) if name in ATA_KNOWN_NAMES.get(a.get("id"),set()) else None
    if a.get("id")==9 and name=="power_on_hours":key="power_on_hours"
    if a.get("id")==194 and name=="temperature_celsius":key="temperature"
    if a.get("id")==241 and name in ("total_lbas_written","total_writes_gb"):key="data_written_bytes"
    if a.get("id")==242 and name in ("total_lbas_read","total_reads_gb"):key="data_read_bytes"
    return key if key in metrics else None

def metric_assessment(key,m,opts):
    v=m.get(key)
    if v is None:return "neutral","Немає даних"
    if key in ("reallocated_sector_count","current_pending_sector_count","offline_uncorrectable","reported_uncorrectable_errors","media_errors","critical_warning") and v>0:
        return "danger","Значення більше 0"
    if key in ("reallocated_event_count","spin_retry_count") and v>0:
        return "warn","Значення більше 0"
    if key=="available_spare" and "available_spare_threshold" in m and v<=m["available_spare_threshold"]:
        return "danger",f"Досягнуто порога резерву: {m['available_spare_threshold']}%"
    limits={"command_timeout":(opts.get("command_timeout_warning",100),False,""),
            "temperature":(opts.get("temperature_warning",60),True," °C"),
            "wear_leveling_count":(opts.get("wear_warning",90),True,"%")}
    if key in limits:
        limit,equal,unit=limits[key]
        if v>=limit if equal else v>limit:
            return "warn",f"Поріг сповіщення: {limit}{unit}"
    return "normal",""

def attribute_assessment(a,metrics,opts):
    key=attribute_metric(metrics,a)
    level,note=metric_assessment(key,metrics,opts) if key else ("normal","")
    val,worst,th=a.get("value"),a.get("worst"),a.get("threshold")
    notes=[note] if note else []
    if type(th) is int and th>0:
        if type(val) is int and val<=th:
            level="danger";notes.append(f"Норм. {val} ≤ поріг {th}")
        elif type(worst) is int and worst<=th:
            if level!="danger":level="warn"
            notes.append(f"Раніше: найгірше {worst} ≤ поріг {th}")
    return level,notes,key

def disk_severity(d,opts):
    """Keep collector/integration contract; supplement local UI history with
    explicit current ATA vendor threshold failures."""
    from protocol import severity
    code,reasons=severity(d,opts)
    if d["read_status"]=="ok":
        failures=[f"SMART {a['id']}: норм. {a['value']} ≤ поріг {a['threshold']}."
                  for a in d.get("attributes",[])
                  if type(a.get("threshold")) is int and a["threshold"]>0
                  and type(a.get("value")) is int and a["value"]<=a["threshold"]]
        if failures: return "yes",failures+reasons
    return code,reasons

# The 0.2.6 database retained reasons with these exact prefixes. Use only the
# reason belonging to the selected metric, never the overall disk severity.
REASON_PREFIXES={
    "reallocated_sector_count":("danger","Перепризначені сектори:"),
    "current_pending_sector_count":("danger","Нестабільні сектори:"),
    "reported_uncorrectable_errors":("danger","Невиправні помилки:"),
    "offline_uncorrectable":("danger","Невиправні сектори:"),
    "media_errors":("danger","Помилки носія:"),
    "critical_warning":("danger","Критичний код NVMe:"),
    "available_spare":("danger","Резерв NVMe досяг"),
    "temperature":("warn","Температура:"),
    "wear_leveling_count":("warn","Зношення:"),
    "command_timeout":("warn","Тайм-аут команд:"),
    "reallocated_event_count":("warn","Події перепризначення:"),
    "spin_retry_count":("warn","Повторні спроби розкручування:"),
}
def recorded_metric_alert(key,reasons):
    candidate=REASON_PREFIXES.get(key)
    if candidate:
        level,prefix=candidate
        for reason in reasons:
            if isinstance(reason,str) and reason.startswith(prefix):return level,reason
    return "",""
