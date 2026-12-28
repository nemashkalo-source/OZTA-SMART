"""Local, read-only Home Assistant Ingress UI. No access without the Supervisor proxy."""
import html
import time
import threading
from urllib.parse import urlsplit,parse_qs,urlencode
from protocol import valid_id,extra_key,extra_label,extra_unit
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from presentation import normalize_snapshot, filesystem_disk, distinct_filesystems, metric_assessment, attribute_assessment, disk_severity
from panel_data import TTL

SUPERVISOR = "172.30.32.2"
METRICS = {
    "temperature": ("Температура", " °C"),
    "power_on_hours": ("Напрацювання", " год"),
    "power_cycle_count": ("Кількість увімкнень", ""),
    "wear_leveling_count": ("Використано ресурсу", "%"),
    "data_written_bytes": ("Записано даних", "bytes"),
    "data_read_bytes": ("Прочитано даних", "bytes"),
    "capacity_bytes": ("Ємність", "bytes"),
    "available_spare": ("Доступний резерв", "%"),
    "available_spare_threshold": ("Поріг резерву", "%"),
    "reallocated_sector_count": ("Перепризначені сектори", ""),
    "reallocated_event_count": ("Події перепризначення", ""),
    "current_pending_sector_count": ("Сектори, що очікують перепризначення", ""),
    "offline_uncorrectable": ("Невиправні сектори", ""),
    "reported_uncorrectable_errors": ("Невиправні помилки", ""),
    "spin_retry_count": ("Повторні спроби розкручування", ""),
    "command_timeout": ("Тайм-аути команд", ""),
    "media_errors": ("Помилки носія", ""),
    "critical_warning": ("Критичний код NVMe", ""),
    "unsafe_shutdowns": ("Аварійні вимкнення", ""),
}
# Translate standard names, not ambiguous vendor-specific raw meanings.
ATTR_LABELS = {
    "reallocated_sector_ct":"Перепризначені сектори",
    "power_cycle_count":"Кількість увімкнень",
    "power_on_hours":"Напрацювання",
    "program_fail_count_chip":"Помилки програмування (чип)",
    "erase_fail_count_chip":"Помилки стирання (чип)",
    "wear_leveling_count":"Вирівнювання зношення",
    "used_rsvd_blk_cnt_chip":"Використані резервні блоки (чип)",
    "used_rsvd_blk_cnt_tot":"Використані резервні блоки",
    "unused_rsvd_blk_cnt_tot":"Невикористані резервні блоки",
    "program_fail_cnt_total":"Помилки програмування",
    "erase_fail_count_total":"Помилки стирання",
    "uncorrectable_error_cnt":"Невиправні помилки",
    "command_timeout":"Тайм-аути команд",
    "temperature_celsius":"Температура",
    "ecc_error_rate":"Корекція помилок ECC",
    "reallocated_event_count":"Події перепризначення",
    "current_pending_sector":"Нестабільні сектори",
    "offline_uncorrectable":"Невиправні сектори",
    "udma_crc_error_count":"Помилки інтерфейсу CRC",
    "total_lbas_written":"Лічильник запису LBA",
    "total_lbas_read":"Лічильник читання LBA",
    "total_writes_gb":"Записано даних, ГБ",
    "total_reads_gb":"Прочитано даних, ГБ",
    "ssd_life_left":"Залишок ресурсу SSD (за виробником)",
    "percent_lifetime_remain":"Залишок ресурсу SSD (за виробником)",
    "raw_read_error_rate":"Помилки читання (RAW)",
    "seek_error_rate":"Помилки позиціонування (RAW)",
    "spin_up_time":"Час розкручування",
    "start_stop_count":"Цикли старту та зупинки",
    "power_off_retract_count":"Аварійні паркування головок",
    "load_cycle_count":"Цикли паркування головок",
    "high_fly_writes":"Записи за межами висоти польоту",
    "reported_uncorrect":"Невиправні помилки",
    "udma_crc_error_count":"Помилки інтерфейсу CRC",
    "used_rsvd_blk_cnt_tot":"Використані резервні блоки",
    "hardware_ecc_recovered":"Виправлення помилок ECC",
    "airflow_temperature_cel":"Температура (потік повітря)",
    "spin_retry_count":"Повторні спроби розкручування",
    "end-to-end_error":"Помилки передавання даних",
    "runtime_bad_block":"Дефектні блоки під час роботи",
    "unknown_attribute":"Атрибут виробника",
    "unknown_ssd_attribute":"Атрибут виробника SSD",

}
def attr_name(a):
    original=a.get("name","")
    label=ATTR_LABELS.get(original.lower())
    return e(label or original or "Атрибут виробника")
def e(value):
    return html.escape(str("—" if value is None else value), quote=True)

def num(value):
    if type(value) is int:return f"{value:,}".replace(",", " ")
    return f"{value:,.1f}".replace(",", " ").replace(".", ",").removesuffix(",0") if isinstance(value,float) else str(value)

def size(value):
    for unit, n in (("ТБ", 10**12), ("ГБ", 10**9), ("МБ", 10**6), ("КБ",10**3)):
        if value >= n: return f"{num(value/n)} {unit}"
    return f"{num(value)} Б"

def fresh(s,now):
    return bool(s and -300<=now-s["generated_at"]<=max(900,3*s["interval"]))

def health(d, options=None):
    code,reasons=disk_severity(d,options or {})
    colors={"no":"good","maybe":"warn","yes":"danger","unknown":"neutral","unsupported":"neutral"}
    status={"no":"Справний","maybe":"Потребує уваги","yes":"Критичне попередження","unknown":"Немає висновку","unsupported":"SMART не підтримується"}[code]
    if code=="unknown":
        status={"standby":"Режим очікування","unavailable":"Недоступний","partial":"Неповні дані"}.get(d["read_status"],status)
    return colors[code],status,reasons

def timestamp(value):
    dt=datetime.fromtimestamp(value,timezone.utc)
    return f'<time datetime="{e(dt.isoformat())}">{e(dt.strftime("%d.%m.%Y %H:%M UTC"))}</time>'

def bar(percent,color):
    return f'<progress class="{color}" max="100" value="{max(0,min(100,percent))}"></progress>'

def fs_html(f):
    percent=max(0,min(100,float(f["percent"])))
    color="danger" if percent>=95 else "warn" if percent>=85 else "normal"
    aliases=f' · також {e(", ".join(f["aliases"]))}' if f.get("aliases") else ""
    return f'<div class="fs {color}"><div class="fs-head"><b>{e(f["mountpoint"])}</b><span>{e(num(percent))}%</span></div>{bar(percent,color)}<small>{e(size(f["used_bytes"]))} / {e(size(f["total_bytes"]))} · вільно {e(size(f["available_bytes"]))}{aliases}</small></div>'

PRIMARY=("temperature","wear_leveling_count","power_on_hours","data_written_bytes","data_read_bytes","power_cycle_count")
def metric_value(key,v):
    if v is None:return "Немає даних"
    unit=METRICS.get(key,("",extra_unit(key)))[1]
    if unit=="bytes":return size(v)
    if key=="power_on_hours":return f"{num(v)} год"
    return num(v)+unit

def history_href(host,disk,metric="",days=7):
    return "./history?"+urlencode({"host":host,"disk":disk,"days":days,**({"metric":metric} if metric else {})})

def indicator_link(host,disk,metric,content,cls="indicator-link"):
    if not valid_id(host) or not valid_id(disk):return content
    return f'<a class="{cls}" href="{e(history_href(host,disk,metric))}">{content}</a>'

def metric_color(key,val,opts):
    return metric_assessment(key,{key:val},opts)[0]

def metric_html(k,m,opts,host="",disk=""):
    val=m.get(k)
    level,_=metric_assessment(k,m,opts)
    fill=bar(val,level) if k=="wear_leveling_count" and val is not None else ""
    if k=="power_on_hours" and val is not None and val>=24:fill=f'<small>{e(num(val/24))} діб</small>'
    body=f'<span>{e(METRICS[k][0])}</span><b>{e(metric_value(k,val))}</b>{fill}'
    return indicator_link(host,disk,k,body,f"metric {level}") if val is not None else f'<div class="metric {level}">{body}</div>'

def attr_row(a,m=None,opts=None,host="",disk=""):
    m=m or {};opts=opts or {}
    aid=a["id"]
    level,notes,key=attribute_assessment(a,m,opts)
    raw=a.get("raw")
    if isinstance(raw,str) and raw.isdecimal() and len(raw)<21:raw=num(int(raw))
    elif type(raw) is int:raw=num(raw)
    original=a.get("name","")
    text=attr_name(a) if original.lower() in ATTR_LABELS or not key else e(METRICS[key][0])
    default_field=next((f for f in ("value","raw","worst","threshold") if a.get(f) is not None),"value")
    default_metric=key or f"ata:{aid}:{default_field}"
    name=indicator_link(host,disk,default_metric,text)
    link_attr=f' data-history="{e(history_href(host,disk,default_metric))}"' if valid_id(host) and valid_id(disk) else ""
    def cell(label,field,value):
        return f'<td data-label="{label}">'+(indicator_link(host,disk,f"ata:{aid}:{field}",e(value)) if value is not None else "—")+'</td>'
    current=indicator_link(host,disk,key,e(metric_value(key,m[key]))) if key else "—"
    note=' · '.join(e(x) for x in notes) or '—'
    return f'<tr class="{level}" data-attribute="{e(aid)}"{link_attr}><td class="attr-id" data-label="№">{e(aid)}</td><td class="attr-title">{name}</td><td data-label="Значення">{current}</td>'+cell("Норм.","value",a.get("value"))+cell("Найгірше","worst",a.get("worst"))+cell("Поріг","threshold",a.get("threshold"))+cell("RAW","raw",raw)+f'<td class="vendor-name">{e(original or "—")}</td><td class="row-note">{note}</td></tr>'

def metric_label(k):
    return METRICS[k][0] if k in METRICS else extra_label(k) if extra_key(k) else k

def metric_row(k,m,opts,host,disk,compact=False):
    level,note=metric_assessment(k,m,opts)
    name=indicator_link(host,disk,k,e(metric_label(k)))
    link_attr=f' data-history="{e(history_href(host,disk,k))}"' if valid_id(host) and valid_id(disk) else ""
    val=indicator_link(host,disk,k,e(metric_value(k,m[k])))
    if compact:
        return f'<tr class="{level}" data-metric="{e(k)}"{link_attr}><td class="attr-title">{name}</td><td>{val}{f'<small class="row-note"> · {e(note)}</small>' if note else ''}</td></tr>'
    return f'<tr class="{level}" data-metric="{e(k)}"{link_attr}><td class="attr-id" data-label="№">—</td><td class="attr-title">{name}</td><td data-label="Значення">{val}</td><td data-label="Норм.">—</td><td data-label="Найгірше">—</td><td data-label="Поріг">—</td><td data-label="RAW">—</td><td class="vendor-name">—</td><td class="row-note">{e(note or "—")}</td></tr>'

def disk_html(d,fs,host_id="",opts=None):
    opts=opts or {}
    m=d["metrics"];color,status,reasons=health(d,opts)
    did=d["id"]
    media={"ssd":"SATA SSD","hdd":"HDD","nvme":"NVMe","unknown":"Накопичувач"}.get(d["kind"],d["kind"])
    if d.get("smart_protocol")=="SCSI":media={"ssd":"SCSI SSD","hdd":"SCSI HDD"}.get(d["kind"],"SCSI / SAS")
    elif d.get("smart_protocol")=="ATA" and d["kind"]=="unknown":media="ATA / SATA"
    cap=f' · {e(size(m["capacity_bytes"]))}' if "capacity_bytes" in m else ""
    passed={"passed":"Загальна перевірка SMART: пройдено","failed":"Загальна перевірка SMART: не пройдено"}.get(m.get("smart_status"),"")
    main_keys=[k for k in PRIMARY if k in m or k=="temperature" or (d["model"].lower().startswith("sk hynix sc311 ") and k in ("data_read_bytes","data_written_bytes")) or (k=="wear_leveling_count" and d["kind"] in ("ssd","nvme"))]
    items="".join(metric_html(k,m,opts,host_id,did) for k in main_keys)
    attrs=d.get("attributes",[])
    # All interpreted metrics without a corresponding ATA row go into the same table.
    represented={attribute_assessment(a,m,opts)[2] for a in attrs}
    additional=[k for k in METRICS if k in m and k not in represented]
    additional.extend(k for k in sorted(m) if extra_key(k))
    compact=not attrs
    ordered=[(attribute_assessment(a,m,opts)[0],attr_row(a,m,opts,host_id,did)) for a in attrs]
    ordered.extend((metric_assessment(k,m,opts)[0],metric_row(k,m,opts,host_id,did,compact)) for k in additional)
    rank={"danger":0,"warn":1,"normal":2,"neutral":3}
    rows="".join(row for _,row in sorted(ordered,key=lambda x:rank[x[0]]))
    table=""
    if rows:
        head='<th>№</th><th>Атрибут / показник</th><th>Значення</th><th>Норм.</th><th>Найгірше</th><th>Поріг</th><th>RAW виробника</th><th>Назва виробника</th><th>Примітка</th>'
        if compact:head='<th>Показник</th><th>Значення</th>'
        table=f'<div class="table smart-table" tabindex="0" role="region" aria-label="Таблиця SMART, горизонтальне прокручування"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div><small class="table-hint">Проблемні показники першими. Натисніть рядок для історії або окреме значення для його графіка. Таблицю можна прокручувати горизонтально. Жовтий — попередження або історичний поріг; червоний — критичний показник.</small>'
    note=""
    if d["model"].strip().upper() in ("ST9500325AS","ST9500325ASG") and attrs:
        note='<p><small>Для підрахунків 5, 188 і 196 цієї моделі використано молодше 16-бітне поле; оригінальний RAW не змінено.</small></p>'
    if d["model"].lower().startswith("sk hynix sc311 ") and not all(k in m for k in ("data_written_bytes","data_read_bytes")):
        note+='<p class="notice">Обсяг читання/запису: формат лічильників виробника не підтверджено. RAW доступний у таблиці.</p>'
    # Only disk-level communication/SMART results belong outside attribute rows.
    reading={"partial":"Частина команд SMART не виконана.","standby":"Накопичувач у режимі очікування.","unavailable":"Не вдалося прочитати SMART.","unsupported":"SMART не підтримується або не передає загальний стан."}.get(d["read_status"],"")
    details=f'<details class="smart-details" data-key="{e(host_id+"-"+did)}" {"open" if color in ("warn","danger") and rows else ""}><summary>Детальні показники ({len(attrs)+len(additional)})</summary>{table}{note}</details>' if rows else ""
    history_link=f'<a class="history-link" href="{e(history_href(host_id,did))}">Історія та графіки →</a>' if valid_id(host_id) else ""
    files=""
    for f in fs:
        name=indicator_link(host_id,did,"fs:"+f["mountpoint"],e(f["mountpoint"]))
        files+=fs_html(f).replace(f'<b>{e(f["mountpoint"])}</b>',f'<b>{name}</b>',1)
    return f'<article class="disk {color}"><div class="drive-head"><div><h3>{e(d["model"])}</h3><small>{e(media)}{cap} · {e(d["path"])}</small></div><span class="pill {color}">{e(status)}</span></div><div class="smart-result">{e(passed)} {e(reading)}</div><div class="metrics">{items}</div>{files}{details}{history_link}</article>'

def machine_html(s,title,address,opts):
    disks=s["disks"];fs=distinct_filesystems(s["filesystems"])
    matches={f["id"]:filesystem_disk(f,disks) for f in fs}
    matched=lambda f,d:matches[f["id"]] is not None and matches[f["id"]]["id"]==d["id"]
    other=[f for f in fs if matches[f["id"]] is None]
    addr=f' · {e(address)}' if address else ""
    status=f'<small>{e(s["os"])}{addr} · Агент {e(s["version"])}</small>'
    header=f'<div class="machine-heading"><div><h2>{e(title)} <span class="count">{len(disks)}</span></h2>{status}</div><div class="machine-time"><span class="online">На зв’язку</span><small>Дані: {timestamp(s["generated_at"])}</small></div></div>'
    out=f'<section class="machine">{header}<div class="drives">'+"".join(disk_html(d,[f for f in fs if matched(f,d)],s["host_id"],opts) for d in disks)+'</div>'
    if not disks:out+='<p class="empty">Фізичні накопичувачі не виявлено.</p>'
    if other:out+='<details class="unmatched" data-key="'+e(s["host_id"]+"-fs")+'"><summary>Інші файлові системи ('+str(len(other))+')</summary><p><small>Логічні томи або розділи без однозначного фізичного накопичувача.</small></p>'+"".join(fs_html(f) for f in other)+'</details>'
    return out+"</section>"

def offline_html(name,address=""):
    return f'<section class="offline"><div><h2>{e(name)}</h2><small>{e(address)}</small></div><span class="pill neutral">Немає актуальних даних</span></section>'

def render(snap,version,now=None,state=None):
    now=time.time() if now is None else now
    active=[];offline=[];local_opts={};notice=""
    if state:
        stamp,payload=state
        local_opts=payload["local_options"]
        for h in payload["hosts"]:
            if now-stamp<=TTL and h["online"] and fresh(h["snapshot"],now):
                active.append((normalize_snapshot(h["snapshot"]),h["name"],h["address"],h["options"]))
            else:offline.append((h["name"],h["address"]))
        if now-stamp>TTL:notice="Зв’язок з інтеграцією втрачено. Віддалені дані не є актуальними."
    else:notice="Додайте знайдену інтеграцію OZTA SMART у «Налаштування → Пристрої та служби» для автоматизацій і віддалених машин."
    if fresh(snap,now):active.insert(0,(normalize_snapshot(snap),snap["name"],"",local_opts))
    else:offline.insert(0,("HAOS",""))
    counts={"good":0,"warn":0,"danger":0,"neutral":0}
    for s,_,_,opts in active:
        for d in s["disks"]:counts[health(d,opts)[0]]+=1
    badges=[("Накопичувачі",sum(counts.values()),"normal"),("Справні",counts["good"],"good"),("Увага",counts["warn"],"warn"),("Критичні",counts["danger"],"danger")]
    if counts["neutral"]:badges.append(("Невідомий стан",counts["neutral"],"neutral"))
    if offline:badges.append(("Машини офлайн",len(offline),"neutral"))
    summary='<div class="overview">'+''.join(f'<div class="total {c}"><span>{e(label)}</span><b>{n}</b></div>' for label,n,c in badges)+'</div>'
    out=summary
    if notice:out+=f'<div class="notice">{e(notice)}</div>'
    out+="".join(machine_html(s,name,address,opts) for s,name,address,opts in active)
    out+="".join(offline_html(name,address) for name,address in offline)
    if not active:out+='<div class="empty">Очікуємо актуальні дані SMART.</div>'
    return out

STYLE="""*{box-sizing:border-box}body{margin:0;background:#f4f6f8;color:#20333e;font:14px/1.45 system-ui,sans-serif}header{position:sticky;top:0;z-index:5;padding:13px 26px;background:#fff;border-bottom:1px solid #dbe4e8;display:flex;align-items:center;justify-content:space-between;gap:12px}header strong{font-size:20px;letter-spacing:.2px;color:#0b5668}header small{margin-left:8px}button{background:#fff;color:#075b73;border:1px solid #b9cdd6;border-radius:7px;padding:8px 13px;font:inherit;font-weight:650;cursor:pointer}button:hover{background:#e9f3f6}button:focus-visible,summary:focus-visible{outline:3px solid #57a5bd;outline-offset:3px}main{max-width:1560px;margin:auto;padding:22px 26px}h2,h3{margin:0;line-height:1.3;overflow-wrap:anywhere}h2{font-size:21px}h3{font-size:15px;font-weight:700}small{color:#5a6d79;font-size:12px}.overview{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}.total{flex:1 1 130px;border:1px solid #dce4e8;background:#fff;border-radius:10px;padding:11px 15px;display:flex;align-items:center;justify-content:space-between;gap:10px}.total span{font-size:13px;font-weight:600}.total b{font-size:24px;font-variant-numeric:tabular-nums}.good{--status:#217849;--surface:#e9f5ed;--line:#b4ddc3;color:var(--status)}.warn{--status:#96560b;--surface:#fff3dc;--line:#e6c383;color:var(--status)}.danger{--status:#b4262c;--surface:#fcebec;--line:#e4a6a9;color:var(--status)}.neutral{--status:#536d7b;--surface:#edf2f5;--line:#cbd8df;color:var(--status)}.normal{--status:#12677c;--surface:#f1f5f7;--line:#d4e2e6}.total.good,.total.warn,.total.danger,.total.neutral{background:var(--surface);border-color:var(--line)}.machine{margin:0 0 24px}.machine-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 0 12px}.machine-heading h2{display:flex;align-items:center;gap:9px}.count{font-size:12px;font-weight:600;color:#576d79;background:#e4eaee;padding:2px 8px;border-radius:15px}.machine-time{text-align:right;display:flex;flex-direction:column;gap:2px}.online{color:#217849;font-size:12px;font-weight:650}.drives{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:12px;align-items:start}.disk{background:white;border:1px solid #d7e1e7;border-top:3px solid var(--status,#7392a3);border-radius:10px;padding:16px;min-width:0;color:#20333e;box-shadow:0 1px 2px #20333e08}.drive-head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:5px}.drive-head h3{font-size:17px}.pill{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);background:var(--surface);color:var(--status);border-radius:6px;padding:4px 8px;font-size:12px;font-weight:700;white-space:nowrap}.pill:before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}.smart-result{font-size:12px;color:#5a6d79;margin:5px 0 10px}.smart-result:empty{display:none}.reasons{font-size:13px;color:var(--status);background:var(--surface);border-left:3px solid var(--status);padding:9px 12px 9px 26px;margin:10px 0;border-radius:5px;overflow-wrap:anywhere}.reasons li+li{margin-top:4px}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(112px,1fr));gap:8px;margin-top:10px}.metric{background:#f3f6f8;padding:8px 10px;border-radius:6px;min-width:0;display:flex;flex-direction:column;gap:2px}.metric span{color:#5a6d79;font-size:12px}.metric b{font-size:16px;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}.metric.warn,.metric.danger{background:var(--surface)}.metric.warn span,.metric.danger span{color:var(--status)}.resource{display:grid;grid-template-columns:1fr auto;gap:4px;margin-top:12px;font-size:12px}.resource progress{grid-column:1/-1}.fs{border-top:1px solid #e4e9ec;margin-top:12px;padding-top:10px}.fs-head{display:flex;align-items:center;justify-content:space-between;gap:12px}.fs-head b{overflow-wrap:anywhere}.fs-head span{font-weight:700;white-space:nowrap}.fs small{overflow-wrap:anywhere}.fs.normal{color:inherit}progress{appearance:none;height:7px;width:100%;border:0;border-radius:7px;overflow:hidden;background:#e5ebef;margin:5px 0}progress::-webkit-progress-bar{background:#e5ebef;border-radius:7px}progress::-webkit-progress-value{background:var(--status,#16748a);border-radius:7px}progress::-moz-progress-bar{background:var(--status,#16748a);border-radius:7px}details{margin-top:12px;border-top:1px solid #dfe7eb;padding-top:10px}summary{cursor:pointer;font-weight:650;color:#075b73;font-size:13px}details[open]>summary{margin-bottom:12px}.extra:empty{display:none}.table{overflow:auto;max-width:100%;margin-top:8px}details h3{font-size:14px;margin-top:15px}table{border-collapse:collapse;width:100%;font-size:12px;min-width:580px}th,td{padding:8px 6px;text-align:left;border-bottom:1px solid #e3e9ed}th{background:#eef3f6;white-space:nowrap}td small{display:block}td:last-child{overflow-wrap:anywhere}tbody tr:nth-child(even){background:#f7f9fa}tbody tr.warn,tbody tr.danger{background:var(--surface);color:var(--status)}.unmatched{background:#fff;border:1px solid #dce4e8;padding:12px 16px;border-radius:8px}.notice,.empty,.offline{background:#edf2f5;border:1px solid #cbd8df;padding:12px 16px;border-radius:8px;color:#435b69;margin-bottom:16px}.offline{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}.offline h2{font-size:19px}#message{font-size:13px;color:#96560b;margin-top:10px}@media(max-width:650px){header{padding:10px 14px}header small{display:none}main{padding:14px}.overview{gap:6px;margin-bottom:18px}.total{flex-basis:110px;padding:9px 10px}.total b{font-size:20px}.machine-heading{align-items:flex-start;gap:6px}.machine-time small{max-width:140px}.disk{padding:12px}.drive-head h3{font-size:15px}.metric b{font-size:15px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}}"""
STYLE+="""
a.indicator-link{color:inherit;font-weight:650;text-decoration:none}
a.metric{color:inherit;text-decoration:none}
a.metric:hover{outline:1px solid #80b7c6}
a:focus-visible,.smart-table:focus-visible{outline:2px solid #167c95;outline-offset:2px}
.smart-details{min-width:0}
.smart-table{overflow-x:auto;overflow-y:hidden;margin-top:10px;max-width:100%;-webkit-overflow-scrolling:touch}
.smart-table table{width:max-content;min-width:100%;table-layout:auto}
.smart-table td,.smart-table th{white-space:nowrap;overflow-wrap:normal;word-break:normal;vertical-align:middle;padding:7px 8px}
.smart-table td[data-label],.smart-table .attr-id{font-variant-numeric:tabular-nums}
.smart-table tr.warn td,.smart-table tr.danger td{background:var(--surface);color:var(--status)}
.smart-table tr.warn td:first-child,.smart-table tr.danger td:first-child{box-shadow:inset 3px 0 var(--status)}
.smart-table tr.warn .attr-title,.smart-table tr.danger .attr-title{font-weight:650}
.smart-table .row-note,.smart-table .vendor-name{font-size:11px;color:#5a6d79}
.smart-table tr[data-history]{cursor:pointer}
.smart-table a{white-space:nowrap;text-decoration:none}
@media(hover:hover){.smart-table tr[data-history]:hover td{box-shadow:inset 0 -1px #a5c8d2}}
.table-hint{display:block;margin-top:8px}
@media(max-width:650px){header{flex-wrap:wrap;gap:7px}.header-actions{gap:5px}.header-actions .action,header button{padding:7px 9px}}
"""
SCRIPT="""const content=document.querySelector('#content'), msg=document.querySelector('#message');
function dates(){for(const t of document.querySelectorAll('time')){const d=new Date(t.dateTime);if(!isNaN(d))t.textContent=d.toLocaleString('uk-UA');}}
dates();let busy=false,last=content.innerHTML;
content.addEventListener('click',event=>{
  if(event.defaultPrevented||event.button!==0||event.target.closest('a,button')||window.getSelection()?.toString())return;
  const row=event.target.closest('tr[data-history]');
  if(row&&content.contains(row))window.location.assign(row.dataset.history);
});
async function refresh(){if(busy)return;busy=true;try{const r=await fetch('./overview',{cache:'no-store',credentials:'same-origin'});if(!r.ok)throw Error('http');const html=await r.text();if(html!==last){const open=new Set([...content.querySelectorAll('details[open]')].map(n=>n.dataset.key));const known=new Set([...content.querySelectorAll('details')].map(n=>n.dataset.key));const x=new Map([...content.querySelectorAll('details[data-key] .smart-table')].map(n=>[n.closest('details').dataset.key,n.scrollLeft]));const y=window.scrollY;const focus=document.activeElement?.closest('details')?.dataset.key;content.innerHTML=html;for(const n of content.querySelectorAll('details')){if(known.has(n.dataset.key))n.open=open.has(n.dataset.key);const table=n.querySelector('.smart-table');if(table&&x.has(n.dataset.key))table.scrollLeft=x.get(n.dataset.key);if(n.dataset.key===focus)n.querySelector('summary')?.focus({preventScroll:true});}dates();window.scrollTo(0,y);last=html;}msg.textContent='';}catch{msg.textContent='Не вдалося оновити дані. Попереднє відображення може бути застарілим.';}finally{busy=false;}}document.querySelector('button').onclick=refresh;setInterval(refresh,30000);"""

def page(snap,version,state=None):
    return f'<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>OZTA SMART</title><link rel="stylesheet" href="./style.css"><link rel="stylesheet" href="./history.css"></head><body><header><div><strong>OZTA SMART</strong><small>Моніторинг накопичувачів · {e(version)}</small></div><div class="header-actions"><a class="action" href="./history">Історія</a><button type="button">Оновити огляд</button></div></header><main><div id="content">{render(snap,version,state=state)}</div><div id="message" role="status"></div></main><script src="./app.js"></script></body></html>'

class IngressHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()
    def log_message(self,*args): pass
    def send(self, code, content, kind="text/plain; charset=utf-8"):
        data=content.encode("utf-8");self.send_response(code)
        self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        self.end_headers();self.wfile.write(data)
    def do_GET(self):
        if self.client_address[0]!=SUPERVISOR: return self.send(403,"Forbidden")
        req=urlsplit(self.path)
        if req.path in ("/history.css","/history.js"):
            import history_ui
            return self.send(200,history_ui.STYLE if req.path.endswith(".css") else history_ui.SCRIPT,"text/css; charset=utf-8" if req.path.endswith(".css") else "text/javascript; charset=utf-8")
        if req.path in ("/history","/history.csv"):
            import history_ui
            from history import PERIODS
            import sqlite3
            try:
                if len(req.query)>4096:raise ValueError("query")
                q=parse_qs(req.query,max_num_fields=5);host=q.get("host",[""])[0];disk=q.get("disk",[""])[0];days=int(q.get("days",["7"])[0]);metric=q.get("metric",[""])[0];page_no=int(q.get("page",["1"])[0])
                if days not in PERIODS or bool(host)!=bool(disk) or (host and not(valid_id(host) and valid_id(disk))) or len(metric)>512 or not 1<=page_no<=100000:raise ValueError("query")
            except (ValueError,TypeError):return self.send(400,"Неправильні параметри")
            store=getattr(self.server.collector,"history",None)
            if req.path=="/history.csv":
                if not store or not host or not store.info(host,disk):return self.send(404,"Немає історії")
                self.send_response(200);self.send_header("Content-Type","text/csv; charset=utf-8")
                self.send_header("Content-Disposition",f'attachment; filename="OZTA-SMART-{disk[:8]}-{days}d.csv"')
                self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
                self.end_headers()
                try:
                    for line in store.export(host,disk,days):self.wfile.write(line.encode("utf-8"))
                except (OSError,sqlite3.Error):pass
                return
            try:return self.send(200,history_ui.history_page(store,self.server.version,host,disk,days,metric,page_no),"text/html; charset=utf-8")
            except (sqlite3.Error,OSError):return self.send(503,history_ui.shell('<div class="notice">Сховище історії тимчасово недоступне.</div>',self.server.version),"text/html; charset=utf-8")
        if self.path=="/": return self.send(200,page(self.server.collector.get(),self.server.version,self.server.collector.get_panel_state()),"text/html; charset=utf-8")
        if self.path=="/overview":return self.send(200,render(self.server.collector.get(),self.server.version,state=self.server.collector.get_panel_state()),"text/html; charset=utf-8")
        if self.path=="/style.css":return self.send(200,STYLE,"text/css; charset=utf-8")
        if self.path=="/app.js":return self.send(200,SCRIPT,"text/javascript; charset=utf-8")
        return self.send(404,"Not found")
    def do_POST(self): return self.send(403 if self.client_address[0]!=SUPERVISOR else 405,"Read only")
    do_PUT=do_POST;do_PATCH=do_POST;do_DELETE=do_POST

def start_panel(collector, version, port=8099):
    server=ThreadingHTTPServer(("0.0.0.0",port),IngressHandler)
    server.collector=collector;server.version=version
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server
