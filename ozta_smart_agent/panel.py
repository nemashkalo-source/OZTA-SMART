"""Local, read-only Home Assistant Ingress UI. No access without the Supervisor proxy."""
import html
import time
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
    "reallocated_sector_count": ("Переназначені сектори", ""),
    "reallocated_event_count": ("Події переназначення", ""),
    "current_pending_sector_count": ("Сектори, що очікують переназначення", ""),
    "offline_uncorrectable": ("Невиправні сектори", ""),
    "reported_uncorrectable_errors": ("Невиправні помилки", ""),
    "spin_retry_count": ("Повторні спроби розкручування", ""),
    "command_timeout": ("Тайм-аути команд (RAW)", ""),
    "media_errors": ("Помилки носія", ""),
    "critical_warning": ("Критичний код NVMe", ""),
    "unsafe_shutdowns": ("Аварійні вимкнення", ""),
}
# Translate standard names, not ambiguous vendor-specific raw meanings.
ATTR_LABELS = {
    "reallocated_sector_ct":"Переназначені сектори",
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
    "reallocated_event_count":"Події переназначення",
    "current_pending_sector":"Нестабільні сектори",
    "offline_uncorrectable":"Невиправні сектори",
    "udma_crc_error_count":"Помилки інтерфейсу CRC",
    "total_lbas_written":"Лічильник запису LBA",
    "total_lbas_read":"Лічильник читання LBA",
}
def attr_name(a):
    original=a.get("name","")
    label=ATTR_LABELS.get(original.lower())
    return f'{e(label)}<br><small>{e(original)}</small>' if label else e(original)
def e(value):
    return html.escape(str("—" if value is None else value), quote=True)

def num(value):
    return f"{value:,.1f}".replace(",", " ").replace(".", ",").removesuffix(",0") if isinstance(value,(int,float)) else str(value)

def size(value):
    for unit, n in (("ТБ", 10**12), ("ГБ", 10**9), ("МБ", 10**6)):
        if value >= n: return f"{num(value/n)} {unit}"
    return f"{num(value)} Б"

def by_disk(f, disks):
    import re
    source=f["device"]
    matches=[d for d in disks if source==d["path"] or (
        re.fullmatch(r"/dev/sd[a-z]+",d["path"]) and re.fullmatch(re.escape(d["path"])+r"[0-9]+",source)) or (
        re.fullmatch(r"/dev/(?:nvme[0-9]+n[0-9]+|mmcblk[0-9]+)",d["path"]) and re.fullmatch(re.escape(d["path"])+r"p[0-9]+",source))]
    return matches[0]["id"] if len(matches)==1 else None

def health(d):
    m=d["metrics"]
    if m.get("smart_status")=="failed":
        return "danger","SMART: несправність"
    rs=d["read_status"]
    if rs=="standby": return "neutral","Режим очікування"
    if rs=="unavailable": return "warn","Зчитування недоступне"
    if any(m.get(k,0)>0 for k in ("reallocated_sector_count","reported_uncorrectable_errors","current_pending_sector_count","offline_uncorrectable","media_errors","critical_warning")):
        return "danger","Виявлено помилки носія"
    if rs=="partial":return "warn","Неповні SMART-дані"
    if rs=="unsupported":return "neutral","SMART недоступний"
    if m.get("temperature",0)>=60 or m.get("wear_leveling_count",0)>=90 or m.get("command_timeout",0)>100 or m.get("reallocated_event_count",0)>0 or m.get("spin_retry_count",0)>0 or ("available_spare" in m and "available_spare_threshold" in m and m["available_spare"]<=m["available_spare_threshold"]):
        return "warn","Потребує уваги"
    if rs=="ok" and m.get("smart_status")=="passed":return "good","SMART: справний"
    return "neutral","Стан невідомий"

def fs_html(f):
    percent=max(0,min(100,float(f["percent"])))
    return f'<div class="fs"><div><b>{e(f["mountpoint"])}</b> <small>{e(f["fstype"])}</small><span>{e(num(percent))}%</span></div><progress max="100" value="{percent}"></progress><small>{e(size(f["used_bytes"]))} зайнято з {e(size(f["total_bytes"]))}; доступно {e(size(f["available_bytes"]))}</small></div>'

def disk_html(d, fs):
    m=d["metrics"]; color,status=health(d)
    labels={"ssd":"SATA SSD","hdd":"HDD","nvme":"NVMe","unknown":"Накопичувач"}
    items = "".join(f'<div class="metric"><span>{e(label)}</span><b>{e(size(m[k]) if unit=="bytes" else num(m[k])+unit)}</b></div>' for k,(label,unit) in METRICS.items() if k in m)
    rows = "".join(f'<tr><td>{e(a["id"])}</td><td>{attr_name(a)}</td><td>{e(a["value"])}</td><td>{e(a["worst"])}</td><td>{e(a["threshold"])}</td><td>{e(a["raw"])}</td></tr>' for a in d.get("attributes",[]))
    # Original attribute names preserved, without guessing vendor meanings.
    attrs = f'<details data-key="{e(d["id"])}"><summary>Атрибути SMART ({len(d.get("attributes",[]))})</summary><div class="table"><table><thead><tr><th>№</th><th>Атрибут виробника</th><th>Норм.</th><th>Найгірше</th><th>Поріг</th><th>RAW</th></tr></thead><tbody>{rows}</tbody></table></div></details>' if rows else ""
    note = '<p class="note">Частина показників не прочитана. Це не підтверджує несправність диска. Докладна діагностика — у журналі застосунку.</p>' if d["read_status"] in ("partial","unavailable","unsupported") else ""
    return f'<article><div class="drive-head"><div><h2>{e(d["model"])}</h2><small>{e(labels.get(d["kind"],d["kind"]))} · {e(d["path"])}</small></div><span class="pill {color}">{e(status)}</span></div>{note}<div class="metrics">{items}</div>{"".join(fs_html(f) for f in fs)}{attrs}</article>'

def render(snap, version, now=None):
    now=time.time() if now is None else now
    if not snap or now-snap["generated_at"]>max(900,3*snap["interval"]):
        return '<div class="empty" role="status">Очікуємо актуальні дані SMART. Перевірте журнал застосунку.</div>'
    disks=snap["disks"]; fs=snap["filesystems"]
    matches={f["id"]:by_disk(f,disks) for f in fs}
    ts=datetime.fromtimestamp(snap["generated_at"],timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    out=f'<section class="machine"><div><h1>{e(snap["name"])}</h1><small>{e(snap["os"])} · {len(disks)} накопичувач(ів) · Агент {e(version)}</small></div><small>Оновлено: <time datetime="{e(datetime.fromtimestamp(snap["generated_at"],timezone.utc).isoformat())}">{e(ts)}</time></small></section>'
    out+='<div class="drives">'+"".join(disk_html(d,[f for f in fs if matches[f["id"]]==d["id"]]) for d in disks)+'</div>'
    if not disks:out+='<p class="empty">Накопичувачі не виявлено.</p>'
    other=[f for f in fs if matches[f["id"]] is None]
    if other:out+='<section class="unmatched"><h2>Файлові системи без однозначного диска</h2>'+"".join(fs_html(f) for f in other)+'</section>'
    return out

STYLE="""*{box-sizing:border-box}body{margin:0;background:#f3f6f8;color:#1d3441;font:15px/1.5 system-ui,sans-serif}header{padding:18px 24px;background:#fff;border-bottom:1px solid #d9e4e9;display:flex;align-items:center;justify-content:space-between;gap:12px}header b{font-size:22px;color:#075b73}button{background:#075b73;color:#fff;border:0;border-radius:8px;padding:10px 16px;font:inherit;font-weight:600;cursor:pointer}main{max-width:1400px;margin:auto;padding:22px}h1,h2{margin:0;line-height:1.3}h1{font-size:24px}h2{font-size:19px;color:#153949}small{color:#607687}.machine{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:6px 0 18px}.drives{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr));gap:18px}article,.unmatched,.empty{border:1px solid #d7e1e7;background:white;border-radius:13px;padding:18px}.drive-head,.fs>div{display:flex;align-items:center;justify-content:space-between;gap:12px}.drive-head{flex-wrap:wrap;padding-bottom:14px}.pill{border-radius:20px;padding:5px 11px;font-weight:600;font-size:13px}.good{background:#e4f4eb;color:#177045}.warn{background:#fff2d9;color:#8a5a08}.danger{background:#fce3e3;color:#a12c2c}.neutral{background:#eaf0f4;color:#506475}.note{background:#fff9ed;color:#785b2c;padding:10px 12px;border-radius:8px}.metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.metric{background:#f4f7f9;border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:4px}.metric span{font-size:13px;color:#607687}.metric b{font-size:18px;overflow-wrap:anywhere}.fs{border-top:1px solid #e2e8ed;padding-top:14px;margin-top:14px}.fs>div span{margin-left:auto;font-weight:600}progress{width:100%;height:13px;accent-color:#087b8d}details{margin-top:15px;border-top:1px solid #e2e8ed;padding-top:12px}summary{cursor:pointer;font-weight:600;color:#075b73}.table{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px;margin-top:12px}th,td{padding:8px;text-align:left;border-bottom:1px solid #e2e8ed}th{background:#edf3f6}tbody tr:nth-child(even){background:#f7f9fb}.unmatched{margin-top:18px}#message{font-size:13px;color:#607687;text-align:right;padding-top:8px}@media(max-width:600px){main{padding:12px}header{padding:12px}header b{font-size:19px}.machine{align-items:flex-start;flex-direction:column}article{padding:13px}.metric b{font-size:16px}}"""
SCRIPT="""const content=document.querySelector('#content'), msg=document.querySelector('#message');
function dates(){for(const t of document.querySelectorAll('time')){const d=new Date(t.dateTime);if(!isNaN(d)) t.textContent=d.toLocaleString('uk-UA');}}
dates();let busy=false,last=content.innerHTML;
async function refresh(){if(busy)return;busy=true;try{const r=await fetch('./overview',{cache:'no-store',credentials:'same-origin'});if(!r.ok)throw Error('http');const html=await r.text();if(html!==last){const open=new Set([...content.querySelectorAll('details[open]')].map(n=>n.dataset.key));const y=window.scrollY;content.innerHTML=html;for(const n of content.querySelectorAll('details'))n.open=open.has(n.dataset.key);dates();window.scrollTo(0,y);last=html;}msg.textContent='';}catch{msg.textContent='Не вдалося оновити дані. Попереднє відображення може бути застарілим.';}finally{busy=false;}}document.querySelector('button').onclick=refresh;setInterval(refresh,60000);"""

def page(snap, version):
    return f'<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>OZTA SMART</title><link rel="stylesheet" href="./style.css"></head><body><header><b>OZTA SMART</b><button type="button">Оновити</button></header><main><div id="content">{render(snap,version)}</div><div id="message" role="status"></div></main><script src="./app.js"></script></body></html>'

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
        if self.path=="/": return self.send(200,page(self.server.collector.get(),self.server.version),"text/html; charset=utf-8")
        if self.path=="/overview":return self.send(200,render(self.server.collector.get(),self.server.version),"text/html; charset=utf-8")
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
