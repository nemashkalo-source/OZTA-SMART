"""A narrow, credentials-free overview payload. No commands or filesystem operations."""
import time
import json
import math
from protocol import valid_id,validate_snapshot,ProtocolError,extra_key

MAX_BYTES=2*1024*1024
MAX_HOSTS=32
TTL=150
OPTIONS={"temperature_warning":(30,100,60),"wear_warning":(50,100,90),"command_timeout_warning":(0,10**9,100)}
METRICS=set("smart_status temperature power_on_hours capacity_bytes wear_leveling_count reallocated_sector_count reported_uncorrectable_errors offline_uncorrectable reallocated_event_count current_pending_sector_count power_cycle_count spin_retry_count command_timeout available_spare available_spare_threshold unsafe_shutdowns critical_warning media_errors data_written_bytes data_read_bytes".split())
def safe_text(value,limit=256):
    if not isinstance(value,str): raise ValueError("text")
    return value[:limit]
def options(value):
    if not isinstance(value,dict):raise ValueError("options")
    return {k:n if type(n:=value.get(k)) is int and lo<=n<=hi else default
            for k,(lo,hi,default) in OPTIONS.items()}
def project_snapshot(s,now=None):
    validate_snapshot(s,now=now)
    result={k:safe_text(s[k]) for k in ("host_id","name","version","os")}
    result.update({k:s[k] for k in ("protocol","generated_at","interval")})
    result["disks"]=[]
    for d in s["disks"]:
        q={k:safe_text(d[k]) for k in ("id","model","path","kind","read_status")}
        q["metrics"]={k:v for k,v in d["metrics"].items() if k in METRICS or extra_key(k)}
        q["smart_protocol"]=d.get("smart_protocol","unknown")
        q["attributes"]=[]
        rows=d.get("attributes",[])
        if not isinstance(rows,list): raise ValueError("attributes")
        for a in rows[:256]:
            if not isinstance(a,dict) or type(a.get("id")) is not int or not 0<=a["id"]<=255:continue
            row={"id":a["id"],"name":safe_text(a.get("name",""),100)}
            for k in ("value","worst","threshold"):
                v=a.get(k);row[k]=v if type(v) is int and 0<=v<=255 else None
            v=a.get("raw")
            row["raw"]=v if type(v) is int and 0<=v<2**64 else safe_text(v,100) if isinstance(v,str) else None
            q["attributes"].append(row)
        result["disks"].append(q)
    result["filesystems"]=[]
    for f in s["filesystems"]:
        q={k:safe_text(f[k],512) for k in ("id","mountpoint","device","fstype")}
        q.update({k:f[k] for k in ("total_bytes","used_bytes","available_bytes","percent")})
        result["filesystems"].append(q)
    return result

def validate_panel(payload,target,now=None):
    if not isinstance(payload,dict) or payload.get("protocol")!=1 or payload.get("target")!=target:raise ValueError("target")
    raw=payload.get("hosts")
    if not isinstance(raw,list) or len(raw)>MAX_HOSTS:raise ValueError("hosts")
    ids={target};hosts=[]
    for h in raw:
        if not isinstance(h,dict) or not valid_id(h.get("id")) or h["id"] in ids:raise ValueError("id")
        ids.add(h["id"])
        if type(h.get("online")) is not bool:raise ValueError("online")
        item={"id":h["id"],"name":safe_text(h["name"],80),"address":safe_text(h.get("address",""),80),
              "online":h["online"],"options":options(h.get("options",{})),"snapshot":None}
        if h["online"]:
            s=project_snapshot(h.get("snapshot"),now=now)
            if s["host_id"]!=h["id"]:raise ValueError("id mismatch")
            item["snapshot"]=s
        hosts.append(item)
    return {"protocol":1,"target":target,"hosts":hosts,"local_options":options(payload.get("local_options",{}))}
