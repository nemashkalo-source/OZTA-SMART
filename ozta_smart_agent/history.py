"""Persistent, local-only history of unique SMART observations. No device writes."""
import csv
import io
import json
import logging
import math
import re
import sqlite3
import threading
import time
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from presentation import normalize_disk, filesystem_disk, distinct_filesystems, disk_severity, recorded_metric_alert
from protocol import valid_id,extra_key

LOG = logging.getLogger("ozta-smart.history")
COUNTERS = {
    "reallocated_sector_count": "Перепризначені сектори",
    "reallocated_event_count":"Події перепризначення",
    "current_pending_sector_count": "Нестабільні сектори",
    "offline_uncorrectable": "Невиправні сектори",
    "reported_uncorrectable_errors": "Невиправні помилки",
    "spin_retry_count":"Повторні спроби розкручування",
    "command_timeout": "Тайм-аути команд",
    "media_errors": "Помилки носія",
    "unsafe_shutdowns": "Аварійні вимкнення",
}
# Do not assert that a vendor-specific counter is a count of failed operations.
UNCERTAIN = {"command_timeout", "reallocated_event_count"}
PERIODS=(1,7,30,365)
SEVERITIES={"no":"Справний","maybe":"Потребує уваги","yes":"Критичне попередження",
            "unknown":"Немає висновку","unsupported":"Не підтримується"}

def dump(x):
    return json.dumps(x,ensure_ascii=False,allow_nan=False,separators=(",",":"))

def stamp(x):
    return datetime.fromtimestamp(x,timezone.utc).isoformat()

def fresh(s,now):
    return bool(s and -300<=now-s["generated_at"]<=max(900,3*s["interval"]))

def iso_number(x):
    return type(x) in (int,float) and math.isfinite(x)

PAGE_SIZE=50
ATA_FIELDS={"value":"Нормоване значення","worst":"Найгірше значення","threshold":"Поріг виробника","raw":"RAW виробника"}

def ata_key(metric):
    match=re.fullmatch(r"ata:([0-9]{1,3}):(value|worst|threshold|raw)",metric or "")
    if match and 0<=int(match[1])<=255:return int(match[1]),match[2]
    return None

def evidence(raw):
    return json.loads(zlib.decompress(raw))

def attributes(raw):
    return {a["id"]:a for a in evidence(raw).get("attributes",[]) if isinstance(a,dict) and type(a.get("id")) is int and 0<=a["id"]<=255}

def chart_number(value,raw_field=False):
    # Compound text and integers that JavaScript cannot represent exactly are
    # available in the chronological table and CSV, never coerced into a graph.
    if raw_field and isinstance(value,str) and re.fullmatch(r"[0-9]{1,20}",value):
        value=int(value)
    return value if iso_number(value) and (not raw_field or 0<=value<=2**53-1) else None

def history_disk(d):
    # Retain original RAW attributes. Do not graph an impossible cumulative byte
    # count (e.g. SC311 firmware packs data in vendor-specific fields). The bound
    # is deliberately very generous: 10 GB/s continuously while powered on.
    # Missing/unverified data is not zero.
    result=normalize_disk(d)
    m=dict(result["metrics"])
    if result["read_status"]!="ok":
        # A partial read is retained as diagnostic evidence, not plotted as a measurement.
        m={k:v for k,v in m.items() if k=="smart_status"}
    else:
        hours=m.get("power_on_hours")
        for k in ("data_written_bytes","data_read_bytes"):
            v=m.get(k)
            if iso_number(hours) and hours>0 and iso_number(v) and v>hours*3600*10**10:
                m.pop(k)
        # The Seagate LOW16 and Hynix derived units are not verified firmware definitions.
        # Preserve their RAW attributes, but do not graph speculative byte totals.
        if result["model"].lower().startswith("sk hynix sc311 "):
            for k in ("data_written_bytes","data_read_bytes"):
                # Agent 0.2.4 does not publish a provenance field. Until verified,
                # never propagate the 241/242-derived GB conversion to history.
                m.pop(k,None)
    return {**result,"metrics":m}

class HistoryStore:
    def __init__(self,path,days=365):
        self.path=Path(path)
        self.days=int(days)
        if not 7<=self.days<=1825: raise ValueError("history days")
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=threading.Lock()
        self.last_prune=0
        self.error=None
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS disks(
                host TEXT NOT NULL,disk TEXT NOT NULL,host_name TEXT NOT NULL,model TEXT NOT NULL,
                path TEXT NOT NULL,last_seen INTEGER NOT NULL, PRIMARY KEY(host,disk));
            CREATE TABLE IF NOT EXISTS samples(
                host TEXT NOT NULL,disk TEXT NOT NULL,ts INTEGER NOT NULL,interval INTEGER NOT NULL,
                status TEXT NOT NULL,severity TEXT NOT NULL,metrics TEXT NOT NULL,raw BLOB NOT NULL,
                PRIMARY KEY(host,disk,ts));
            CREATE INDEX IF NOT EXISTS samples_age ON samples(ts);
            CREATE TABLE IF NOT EXISTS events(
                host TEXT NOT NULL,disk TEXT NOT NULL,ts INTEGER NOT NULL,level TEXT NOT NULL,
                message TEXT NOT NULL, PRIMARY KEY(host,disk,ts,message));
            CREATE INDEX IF NOT EXISTS events_age ON events(ts);
            """)
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=3)
        db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def record(self,s,host_name,opts=None,now=None):
        now=time.time() if now is None else now
        if not fresh(s,now):return
        try:
            with self.lock, self.connect() as db:
                ts=int(s["generated_at"]);host=s["host_id"]
                if not valid_id(host):return
                fs=distinct_filesystems(s["filesystems"])
                for original in s["disks"]:
                    disk=original["id"]
                    if not valid_id(disk):continue
                    prev=db.execute("SELECT * FROM samples WHERE host=? AND disk=? ORDER BY ts DESC LIMIT 1",(host,disk)).fetchone()
                    # Retransmission every 30 seconds, restarts, clock regressions:
                    # one observation at its native timestamp, no synthetic samples.
                    if prev and ts<=prev["ts"]:continue
                    d=history_disk(original)
                    metrics=dict(d["metrics"])
                    assigned=[f for f in fs if (match:=filesystem_disk(f,s["disks"])) and match["id"]==disk]
                    for f in assigned: metrics["fs:"+f["mountpoint"]]=f["percent"]
                    level,reasons=disk_severity(normalize_disk(original),opts or {})
                    # Keep exact source rows, including raw representations and input metrics.
                    evidence={"attributes":original.get("attributes",[]),"source_metrics":original["metrics"],
                              "filesystems":assigned,"reasons":reasons}
                    blob=zlib.compress(dump(evidence).encode(),6)
                    db.execute("INSERT INTO samples VALUES(?,?,?,?,?,?,?,?)",
                               (host,disk,ts,int(s["interval"]),d["read_status"],level,dump(metrics),blob))
                    db.execute("""INSERT INTO disks VALUES(?,?,?,?,?,?)
                               ON CONFLICT(host,disk) DO UPDATE SET host_name=excluded.host_name,
                               model=excluded.model,path=excluded.path,last_seen=excluded.last_seen""",
                               (host,disk,host_name,d["model"],d["path"],ts))
                    def event(l,msg):
                        db.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)",(host,disk,ts,l,msg))
                    if prev is None:
                        event(level,"Початковий стан: "+SEVERITIES[level]+". "+(" ".join(reasons) if reasons else "Нові помилки не визначалися."))
                    else:
                        if prev["severity"]!=level:
                            event(level,"Стан змінився: "+SEVERITIES.get(prev["severity"],prev["severity"])+" → "+SEVERITIES[level]+". "+" ".join(reasons))
                        # Only compare two successful reads; never assume missing values zero.
                        if d["read_status"]=="ok":
                            earlier=prev if prev["status"]=="ok" else db.execute("SELECT metrics FROM samples WHERE host=? AND disk=? AND status='ok' AND ts<? ORDER BY ts DESC LIMIT 1",(host,disk,ts)).fetchone()
                            old=json.loads(earlier["metrics"]) if earlier else {}
                            for k,label in COUNTERS.items():
                                a,b=old.get(k),metrics.get(k)
                                if not (iso_number(a) and iso_number(b)) or a==b:continue
                                if b>a:
                                    text=f"{label}: {a} → {b} (+{b-a})."
                                    if k in UNCERTAIN: text+=" Зміна лічильника; формат RAW потребує перевірки."
                                    event("maybe",text)
                                else:
                                    event("unknown",f"{label}: {a} → {b}. Лічильник зменшився; можливе скидання або зміна формату.")
                if now-self.last_prune>=3600:
                    self.prune(db,now)
                    self.last_prune=now
            self.error=None
        except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,OverflowError) as exc:
            if self.error!=type(exc).__name__:LOG.error("Історію не записано: %s",type(exc).__name__)
            self.error=type(exc).__name__

    def prune(self,db,now):
        cutoff=int(now)-self.days*86400
        db.execute("DELETE FROM samples WHERE ts<?",(cutoff,))
        db.execute("DELETE FROM events WHERE ts<?",(cutoff,))
        db.execute("DELETE FROM disks WHERE last_seen<?",(cutoff,))

    def list_disks(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM disks ORDER BY host_name,model,disk")]

    def info(self,host,disk):
        with self.connect() as db:
            r=db.execute("SELECT * FROM disks WHERE host=? AND disk=?",(host,disk)).fetchone()
            return dict(r) if r else None

    def read(self,host,disk,days,metric=None,now=None,page=1):
        now=int(time.time() if now is None else now);start=now-days*86400
        span=max(60,math.ceil(days*86400/240))
        keys=set();buckets={};first=last=None;last_ts=None;gap=False;n=0
        selected=ata_key(metric)
        names={}
        with self.connect() as db:
            # All prior 0.2.6 samples already contain the original ATA rows.
            # No database migration, extra samples, or destructive rewrite.
            params=(host,disk,start,now+300)
            recent_source=db.execute("SELECT raw FROM samples WHERE host=? AND disk=? AND ts BETWEEN ? AND ? AND status='ok' ORDER BY ts DESC LIMIT 1",params).fetchone()
            if recent_source:
                names.update((i,a.get("name","")) for i,a in attributes(recent_source["raw"]).items())
            cols="ts,interval,status,metrics"+(",raw" if selected else "")
            for r in db.execute(f"SELECT {cols} FROM samples WHERE host=? AND disk=? AND ts BETWEEN ? AND ? ORDER BY ts",params):
                n+=1
                m=json.loads(r["metrics"])
                if r["status"]!="ok":
                    gap=True
                    continue
                keys.update(k for k,v in m.items() if iso_number(v))
                if selected:
                    aid,field=selected
                    a=attributes(r["raw"]).get(aid)
                    if a:names[aid]=a.get("name","")
                    v=chart_number(a.get(field) if a else None,field=="raw")
                else:
                    v=chart_number(m.get(metric))
                    if extra_key(metric) and type(v) is int and abs(v)>2**53-1:v=None
                if v is None:
                    gap=True
                    continue
                t=r["ts"]
                gap=gap or (last_ts is not None and t-last_ts>max(900,3*r["interval"]))
                if first is None:first=(t,v)
                last=(t,v);last_ts=t
                bucket=(t-start)//span
                if bucket not in buckets:buckets[bucket]=[t,v,v,v,gap]
                else:
                    # Don't bridge missing measurements in the same bucket.
                    b=buckets[bucket];b[0]=t;b[1]=min(b[1],v);b[2]=max(b[2],v);b[3]=v;b[4]=b[4] or gap
                gap=False
            events=[dict(r) for r in db.execute("SELECT ts,level,message FROM events WHERE host=? AND disk=? AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 200",params)]
            pages=max(1,math.ceil(n/PAGE_SIZE));page=max(1,min(page,pages))
            recent=[]
            for r in db.execute("SELECT ts,status,severity,metrics,raw FROM samples WHERE host=? AND disk=? AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT ? OFFSET ?",(*params,PAGE_SIZE,(page-1)*PAGE_SIZE)):
                row=dict(r)
                if selected:
                    a=attributes(row.pop("raw")).get(selected[0])
                    row["measurement"]=a.get(selected[1]) if a else None
                    row["attribute"]=a
                else:
                    row["measurement"]=json.loads(row["metrics"]).get(metric)
                    if row["status"]=="ok" and row["measurement"] is not None:
                        row["alert"],row["reason"]=recorded_metric_alert(metric,evidence(row["raw"]).get("reasons",[]))
                    row.pop("raw")
                recent.append(row)
        return {"keys":sorted(keys),"attributes":names,"points":list(buckets.values()),"first":first,"last":last,"events":events,"recent":recent,"count":n,"start":start,"end":now,"page":page,"pages":pages}

    def export(self,host,disk,days,now=None):
        now=int(time.time() if now is None else now)
        with self.connect() as db:
            rows=db.execute("SELECT * FROM samples WHERE host=? AND disk=? AND ts BETWEEN ? AND ? ORDER BY ts",(host,disk,now-days*86400,now+300))
            buf=io.StringIO();w=csv.writer(buf,delimiter=";")
            def line(*items):
                buf.seek(0);buf.truncate(0);w.writerow(items);return buf.getvalue()
            # Fixed metric columns + complete RAW and filesystem JSON. Cells that
            # contain vendor-controlled text are JSON objects or known enum values.
            columns=["temperature","wear_leveling_count","power_on_hours","data_written_bytes","data_read_bytes","reallocated_sector_count","reallocated_event_count","current_pending_sector_count","offline_uncorrectable","reported_uncorrectable_errors","command_timeout","media_errors","unsafe_shutdowns","available_spare","power_cycle_count","spin_retry_count","critical_warning"]
            yield "\ufeff"+line("time_utc","read_status","health",*columns,"metrics_json","source_metrics_json","attributes_json","filesystems_json","reasons_json")
            for r in rows:
                m=json.loads(r["metrics"]);raw=json.loads(zlib.decompress(r["raw"]))
                yield line(stamp(r["ts"]),r["status"],r["severity"],*(m.get(k,"") for k in columns),r["metrics"],dump(raw["source_metrics"]),dump(raw["attributes"]),dump(raw["filesystems"]),dump(raw["reasons"]))
