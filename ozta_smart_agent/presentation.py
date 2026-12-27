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
