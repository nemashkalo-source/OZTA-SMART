"""History screens served only through authenticated Home Assistant Ingress."""
import json
from urllib.parse import urlencode
from history import PERIODS,SEVERITIES,ATA_FIELDS,ata_key
from panel import e, timestamp, num, metric_value, metric_label, METRICS, ATTR_LABELS
from protocol import extra_key,extra_unit

COLORS={"no":"good","maybe":"warn","yes":"danger","unknown":"neutral","unsupported":"neutral"}
READ={"ok":"Зчитано","partial":"Неповні дані","unavailable":"Недоступно","standby":"Очікування","unsupported":"Не підтримується"}
PERIOD_NAMES={1:"Доба",7:"Тиждень",30:"Місяць",365:"Рік"}

def url(host="",disk="",days=7,metric="",endpoint="history",page=1):
    args={"days":days}
    if host and disk:args.update(host=host,disk=disk)
    if metric:args["metric"]=metric
    if page>1:args["page"]=page
    return "./"+endpoint+"?"+urlencode(args)

def attr_label(aid,name):
    return f'{aid} · {ATTR_LABELS.get(name.lower(),name or "Атрибут виробника")}'

def label(key,attributes=None):
    if key=="events":return "Журнал накопичувача"
    attr=ata_key(key)
    if attr:
        aid,field=attr;name=(attributes or {}).get(aid,"")
        return attr_label(aid,name)+" · "+ATA_FIELDS[field]
    return "Заповненість "+key[3:] if key.startswith("fs:") else metric_label(key)

def val(key,x):
    if x is None:return "—"
    if ata_key(key) and isinstance(x,str):
        return x
    return num(x)+"%" if key.startswith("fs:") else metric_value(key,x) if key in METRICS or extra_key(key) else num(x)

def shell(body,version):
    return f"""<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Історія · OZTA SMART</title><link rel="stylesheet" href="./style.css"><link rel="stylesheet" href="./history.css"></head><body><header><div><strong>OZTA SMART</strong><small>Історія · {e(version)}</small></div><a class="action" href="./">Огляд</a></header><main>{body}</main><script src="./history.js"></script></body></html>"""

def history_page(store,version,host="",disk="",days=7,metric="",page=1):
    if store is None:return shell('<div class="notice">Сховище історії недоступне. Перевірте журнал застосунку.</div>',version)
    warning='<p class="notice">Не вдалося записати останні дані. Перевірте журнал застосунку.</p>' if store.error else ""
    retention=f'<p><small>Зберігання: {store.days} днів. Накопичена історія від версії 0.2.6 збережена.</small></p>'
    if not host or not disk:
        links="".join(f'<a class="history-device" href="{e(url(d["host"],d["disk"],days))}"><b>{e(d["model"])}</b><span>{e(d["host_name"])} · {e(d["path"])}</span><small>Останній запис: {timestamp(d["last_seen"])}</small></a>' for d in store.list_disks())
        return shell('<h2>Історія накопичувачів</h2>'+retention+warning+('<div class="history-devices">'+links+'</div>' if links else '<div class="empty">Очікуємо перший запис SMART. Дані почнуть накопичуватися автоматично.</div>'),version)
    d=store.info(host,disk)
    if not d:return shell('<a href="./history">← Усі накопичувачі</a><p class="empty">Для цього накопичувача ще немає збережених даних.</p>',version)
    data=store.read(host,disk,days,metric,page=page)
    attrs=data["attributes"]
    keys=[k for k in data["keys"] if k in METRICS or extra_key(k) or k.startswith("fs:")]
    # The list is a navigation menu, not an automatic temperature selection.
    # All four fields for a selected ATA row share its separate history page.
    attr_keys=[f"ata:{aid}:value" for aid in sorted(attrs)]
    selected=ata_key(metric)
    if selected and selected[0] not in attrs:attr_keys.append(f"ata:{selected[0]}:value")
    periods="".join(f'<a class="action {"selected" if p==days else ""}" href="{e(url(host,disk,p,metric))}">{PERIOD_NAMES[p]}</a>' for p in PERIODS)
    title=f'<div class="history-head"><div><a href="./history">← Усі накопичувачі</a><h2>{e(d["model"])}</h2><small>{e(d["host_name"])} · {e(d["path"])}</small></div><a class="action" href="{e(url(host,disk,days,endpoint="history.csv"))}" download>Експорт CSV</a></div>'
    nav=f'<nav class="history-periods"><a class="action {"selected" if not metric else ""}" href="{e(url(host,disk,days))}">Показники</a><a class="action {"selected" if metric=="events" else ""}" href="{e(url(host,disk,days,"events"))}">Журнал накопичувача</a></nav>'
    toolbar=f'<div class="history-toolbar"><div class="history-periods">{periods}</div></div>'
    top=title+retention+warning+nav
    if metric=="events":
        events="".join(f'<tr><td>{timestamp(x["ts"])}</td><td><span class="pill {COLORS.get(x["level"],"neutral")}">{e(SEVERITIES.get(x["level"],x["level"]))}</span></td><td>{e(x["message"])}</td></tr>' for x in data["events"])
        contents='<div class="table"><table><thead><tr><th>Час</th><th>Стан диска</th><th>Подія</th></tr></thead><tbody>'+events+'</tbody></table></div>' if events else '<p>Подій немає.</p>'
        return shell(top+f'<section class="history-section"><h3>Журнал змін і попереджень накопичувача</h3>{toolbar}<small>До 200 останніх подій; початковий стан не означає нову помилку.</small>{contents}</section>',version)
    if not metric:
        links=lambda items:"".join(f'<a class="history-device" href="{e(url(host,disk,days,k))}"><b>{e(label(k,attrs) if not ata_key(k) else attr_label(ata_key(k)[0],attrs.get(ata_key(k)[0],"")))}</b></a>' for k in items)
        blocks=('<h3>Показники накопичувача</h3><div class="history-devices indicators">'+links(sorted(keys,key=label))+'</div>' if keys else "")+('<h3>Атрибути ATA SMART</h3><div class="history-devices indicators">'+links(attr_keys)+'</div>' if attr_keys else "")
        return shell(top+f'<section class="history-section">{toolbar}<small>Записів за період: {data["count"]}</small>{blocks or "<p>Немає доступних вимірювань.</p>"}</section>',version)
    chosen=f"ata:{selected[0]}:value" if selected else metric
    options_list=sorted(keys,key=label)+attr_keys
    if chosen not in options_list:options_list.append(chosen)
    options="".join(f'<option value="{e(url(host,disk,days,metric if k==chosen else k))}" {"selected" if k==chosen else ""}>{e(label(k,attrs) if not ata_key(k) else attr_label(ata_key(k)[0],attrs.get(ata_key(k)[0],"")))}</option>' for k in options_list)
    selector=f'<label class="metric-select">Показник<select id="metric">{options}</select></label>'
    fields=""
    if selected:
        aid,active=selected
        fields='<nav class="history-periods field-tabs">'+"".join(f'<a class="action {"selected" if f==active else ""}" href="{e(url(host,disk,days,f"ata:{aid}:{f}"))}">{e(title)}</a>' for f,title in ATA_FIELDS.items())+'</nav>'
        original=attrs.get(aid,"")
        if original:fields+=f'<small>Назва виробника: {e(original)}</small>'
    chart=""
    if data["points"]:
        a,b=data["first"],data["last"]
        diff=b[1]-a[1];delta=val(metric,abs(diff));prefix="+" if diff>0 else "−" if diff<0 else ""
        summaries=f'<div class="history-summary"><div><small>На початку</small><b>{e(val(metric,a[1]))}</b></div><div><small>Останнє значення у періоді</small><b>{e(val(metric,b[1]))}</b></div><div><small>Зміна за період</small><b>{e(prefix+delta)}</b></div></div>'
        points=data["points"]; yunit=METRICS.get(metric,("",extra_unit(metric)))[1];scale=1
        if yunit=="bytes":
            hi=max(x[2] for x in points)
            scale,yunit=next(((n,u) for n,u in [(10**12,"ТБ"),(10**9,"ГБ"),(10**6,"МБ"),(10**3,"КБ"),(1,"Б")] if hi>=n),(1,"Б"))
        if metric.startswith("fs:"):yunit="%"
        payload={"points":[[p[0],p[1]/scale,p[2]/scale,p[3]/scale,p[4]] for p in points],"start":data["start"],"end":data["end"],"unit":yunit.strip()}
        chart=summaries+f'<div class="chart-wrap"><canvas id="chart" role="img" aria-label="{e(label(metric,attrs))}: історія" data-series="{e(json.dumps(payload,separators=(",",":")))}"></canvas></div><small>За довгі періоди: діапазон мінімум–максимум та останній вимір у кожному інтервалі. Прогалини — відсутні вимірювання.</small>'
    else:chart='<div class="empty">Немає числових вимірювань для графіка за вибраний період.</div>'
    if metric in ("command_timeout","reallocated_event_count"):
        chart+='<p class="notice">Формат RAW залежить від виробника. Зміна цього значення не є підтвердженою кількістю нових помилок.</p>'
    if (selected and selected[1]=="raw") or extra_key(metric):
        chart+='<p><small>RAW збережено точно. Складені текстові поля та числа поза точною розрядністю графіка відображаються у таблиці без перетворення.</small></p>'
    rows=[]
    for r in data["recent"]:
        value=r["measurement"]
        a=r.get("attribute");threshold=a.get("threshold") if a else None
        level=r.get("alert","");th_cell=""
        note=f'<small class="measurement-note">{e(r["reason"])}</small>' if r.get("reason") else ""
        if selected and selected[1] in ("value","worst"):
            if r["status"]=="ok" and type(value) is int and type(threshold) is int and threshold>0 and value<=threshold:
                level="danger" if selected[1]=="value" else "warn"
            th_cell=f'<td data-label="Поріг">{e(val("ata:0:threshold",threshold))}</td>'
        rows.append(f'<tr class="{level}"><td data-label="Час">{timestamp(r["ts"])}</td><td data-label="Значення">{e(val(metric,value))}{note}</td>{th_cell}<td data-label="Зчитування">{e(READ.get(r["status"],r["status"]))}</td></tr>')
    pager=""
    if data["pages"]>1:
        pager='<nav class="history-pagination">'
        if data["page"]>1:pager+=f'<a class="action" href="{e(url(host,disk,days,metric,page=data["page"]-1))}#measurements">‹ Новіші</a>'
        pager+=f'<span>Сторінка {data["page"]} / {data["pages"]}</span>'
        if data["page"]<data["pages"]:pager+=f'<a class="action" href="{e(url(host,disk,days,metric,page=data["page"]+1))}#measurements">Старіші ›</a>'
        pager+='</nav>'
    th='<th>Поріг</th>' if selected and selected[1] in ("value","worst") else ""
    measurements=f'<section id="measurements" class="history-section"><h3>Вимірювання · {e(label(metric,attrs))}</h3><div class="table measurements-table"><table><thead><tr><th>Час</th><th>Значення</th>{th}<th>Зчитування</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>{pager}</section>'
    return shell(top+f'<section class="history-section"><h3>{e(label(metric,attrs))}</h3>{toolbar}{selector}{fields}<small>Записів за період: {data["count"]}</small>{chart}</section>'+measurements,version)

STYLE="""a{color:#075b73}.action{display:inline-flex;align-items:center;text-decoration:none;background:#fff;color:#075b73;border:1px solid #b9cdd6;border-radius:7px;padding:8px 13px;font-weight:650;white-space:nowrap}.action:hover,.history-device:hover{background:#e9f3f6}.action.selected{background:#075b73;color:white;border-color:#075b73}.history-head,.history-toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}.history-head h2{margin:6px 0}.history-periods{display:flex;gap:6px;flex-wrap:wrap}.history-section{background:white;border:1px solid #d7e1e7;padding:18px;border-radius:10px;margin:16px 0;min-width:0}.history-section h3{margin-bottom:6px}.history-section .table{margin-top:12px}.metric-select{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.metric-select select{max-width:100%;padding:8px;border:1px solid #b9cdd6;border-radius:6px;color:#20333e;font:inherit;background:white}.history-summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}.history-summary>div{background:#f1f5f7;padding:12px;border-radius:7px;display:flex;flex-direction:column}.history-summary b{font-size:21px;overflow-wrap:anywhere}.chart-wrap{height:260px;margin:8px 0;position:relative;min-width:0}.chart-wrap canvas{width:100%;height:100%;display:block}.history-devices{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px}.history-device{display:flex;flex-direction:column;gap:6px;text-decoration:none;background:white;border:1px solid #d7e1e7;border-radius:10px;padding:14px;color:#20333e}.history-device b{font-size:16px}.header-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.history-link{display:inline-block;color:#075b73;font-weight:650;margin-top:10px;text-decoration:none}.history-section td:last-child{white-space:normal;overflow-wrap:anywhere}@media(max-width:600px){.history-section{padding:12px}.chart-wrap{height:220px}.history-toolbar{align-items:flex-start;flex-direction:column}}"""
STYLE+="""
.history-head{margin-bottom:8px}.history-section h3{margin:12px 0 10px}
.metric-select{margin:12px 0}.metric-select select{min-width:0;max-width:100%}
.field-tabs{margin:10px 0}
.indicators{grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:7px}
.indicators .history-device{padding:10px 12px}
.indicators .history-device b{font-size:14px;overflow-wrap:anywhere}
.history-pagination{display:flex;gap:10px;align-items:center;justify-content:center;flex-wrap:wrap;margin-top:12px}
.history-section .measurements-table table{min-width:100%;width:max-content;table-layout:auto}
.measurements-table td,.measurements-table th{white-space:nowrap;overflow-wrap:normal;word-break:normal}.measurement-note{display:block;color:inherit;font-size:11px;margin-top:4px}
.measurements-table tr.warn td,.measurements-table tr.danger td{background:var(--surface);color:var(--status)}
#measurements{scroll-margin-top:90px}
@media(max-width:600px){.history-summary{grid-template-columns:repeat(2,minmax(0,1fr))}.history-summary>div:last-child{grid-column:1/-1}.measurements-table td,.measurements-table th{padding:8px 5px;font-size:12px}.history-section .history-periods{gap:5px}.history-section .action{padding:7px 9px}}
"""
SCRIPT="""'use strict';
document.querySelectorAll('time').forEach(t=>{const d=new Date(t.dateTime);if(!isNaN(d))t.textContent=d.toLocaleString('uk-UA');});
const select=document.getElementById('metric');if(select)select.addEventListener('change',()=>location.href=select.value);
const c=document.getElementById('chart');
if(c){const s=JSON.parse(c.dataset.series);const draw=()=>{
 const w=c.clientWidth,h=c.clientHeight,scale=window.devicePixelRatio||1;if(!w||!h)return;
 c.width=w*scale;c.height=h*scale;const g=c.getContext('2d');g.scale(scale,scale);
 const L=Math.min(85,w*.24),R=12,T=15,B=36,W=Math.max(1,w-L-R),H=h-T-B;
 const vals=s.points.flatMap(p=>[p[1],p[2]]);let lo=Math.min(...vals),hi=Math.max(...vals);
 if(hi===lo){let pad=Math.max(Math.abs(hi)*.04,1);lo=Math.max(0,lo-pad);hi+=pad;}
 const xx=t=>L+Math.max(0,Math.min(1,(t-s.start)/(Math.max(1,s.end-s.start))))*W;
 const yy=v=>T+(hi-v)/(hi-lo)*H;
 const fmt=v=>new Intl.NumberFormat('uk-UA',{maximumFractionDigits:2,notation:Math.abs(v)>=1e6?'compact':'standard'}).format(v);
 g.font='11px system-ui';g.fillStyle='#536d7b';g.textAlign='right';g.textBaseline='middle';
 for(let i=0;i<=4;i++){const y=T+i*H/4;g.strokeStyle='#dce4e8';g.beginPath();g.moveTo(L,y);g.lineTo(w-R,y);g.stroke();g.fillText(fmt(hi-(hi-lo)*i/4)+(s.unit?' '+s.unit:''),L-5,y);}
 g.textAlign='center';g.textBaseline='top';for(let i=0;i<=3;i++){let t=s.start+(s.end-s.start)*i/3,d=new Date(t*1000);let text=(s.end-s.start<=86400?d.toLocaleTimeString('uk-UA',{hour:'2-digit',minute:'2-digit'}):d.toLocaleDateString('uk-UA',{day:'2-digit',month:'2-digit'}));g.fillText(text,L+i*W/3,h-B+8);}
 let prev=null;for(const p of s.points){let x=xx(p[0]),y=yy(p[3]);g.strokeStyle='#9dc4cc';g.beginPath();g.moveTo(x,yy(p[1]));g.lineTo(x,yy(p[2]));g.stroke();g.strokeStyle='#08788a';g.fillStyle='#08788a';g.lineWidth=1.8;if(prev&&!p[4]){g.beginPath();g.moveTo(prev[0],prev[1]);g.lineTo(x,y);g.stroke();}g.beginPath();g.arc(x,y,2,0,Math.PI*2);g.fill();prev=[x,y];}
 };new ResizeObserver(draw).observe(c);draw();}
"""
