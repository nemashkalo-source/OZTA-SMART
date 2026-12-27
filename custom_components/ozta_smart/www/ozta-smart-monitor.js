/* OZTA SMART 0.2.1 — read-only Home Assistant dashboard. */
const VERSION = '0.2.1';
const KEYS = {
  attention_reasons: ['attention_reasons'], attention_needed: ['attention_needed'],
  health: ['health'], smart_status: ['smart_status'], standby: ['standby'],
  temperature: ['temperature'], power_on_hours: ['power_on_hours','power_on_time'],
  data_written: ['data_written_bytes','data_written','total_data_written'], data_read: ['data_read_bytes','data_read','total_data_read'],
  capacity_bytes:['capacity_bytes'],read_status:['read_status'],offline_uncorrectable:['offline_uncorrectable'],
  wear_leveling_count: ['wear_leveling_count','wear_level','wear_level_used','percentage_used'],
  reallocated_sector_count: ['reallocated_sector_count','reallocated_sectors'],
  reported_uncorrectable_errors: ['reported_uncorrectable_errors','uncorrectable_errors'],
  reallocated_event_count: ['reallocated_event_count','reallocated_events'],
  current_pending_sector_count: ['current_pending_sector_count','pending_sectors'],
  power_cycle_count: ['power_cycle_count'], spin_retry_count: ['spin_retry_count'],
  command_timeout: ['command_timeout'], available_spare_threshold: ['available_spare_threshold'],
  available_spare: ['available_spare'], unsafe_shutdowns: ['unsafe_shutdowns'],
  critical_warning: ['critical_warning'], media_errors: ['media_errors'],
  agent_status: ['agent_status'], agent_version: ['agent_version'], os: ['os','operating_system'],
  disk_usage: ['disk_usage','percent_disk_used','disk_usage_percent','disk_usage_percentage'],
  pool_state: ['pool_state','zfs_state','zfs_pool_state','state'],
};
const LABELS = {
  capacity_bytes:'Ємність',read_status:'Зчитування SMART',offline_uncorrectable:'Невиправні сектори',attention_needed:'Стан накопичувача', health:'Справність', smart_status:'Перевірка SMART',
  standby:'Режим очікування', temperature:'Температура', power_on_hours:'Напрацювання',
  data_written:'Записано даних', data_read:'Прочитано даних',
  wear_leveling_count:'Зношення', reallocated_sector_count:'Перепризначені сектори',
  reported_uncorrectable_errors:'Невиправні помилки', reallocated_event_count:'Події перепризначення',
  current_pending_sector_count:'Нестабільні сектори', power_cycle_count:'Цикли живлення',
  spin_retry_count:'Повторні спроби розкручування', command_timeout:'Тайм-аут команд (RAW)',
  available_spare:'Доступний резерв', available_spare_threshold:'Мінімальний резерв',
  unsafe_shutdowns:'Некоректні вимкнення', critical_warning:'Критичне попередження',
  media_errors:'Помилки носія', agent_status:'Зв’язок', agent_version:'Версія агента',
  os:'Операційна система', disk_usage:'Заповнено', pool_state:'Стан пулу'
};
const STATUS = {
  good:['Норма','✓'], warn:['Потребує уваги','!'], bad:['Критичний стан','!'],
  unknown:['Немає даних','?'], unsupported:['SMART недоступний','—']
};
const TR = [
  [/Reallocated (?:Sector Count|Logical Sectors|sectors)/gi,'Перепризначені сектори'],
  [/Reallocated (?:Event Count|events)/gi,'Події перепризначення'],
  [/Current Pending Sector Count|Pending sectors/gi,'Нестабільні сектори'],
  [/Reported Uncorrectable Errors|Uncorrectable errors/gi,'Невиправні помилки'],
  [/Command timeout(?: count)?/gi,'Тайм-аут команд'],
  [/Spin Retry Count|Spin retries/gi,'Повторні спроби розкручування'],
  [/Available spare threshold/gi,'Мінімальний резерв'],[/Available spare/gi,'Доступний резерв'],
  [/Percentage used|Wear Level(?:ing)?(?: \(% Used\))?/gi,'Зношення'],
  [/Critical warning/gi,'Критичне попередження'],[/Media errors/gi,'Помилки носія'],
  [/SMART data not available right now/gi,'Дані SMART тимчасово недоступні'],
  [/SMART (?:status )?failed/gi,'Перевірка SMART не пройдена'],
  [/No issues detected/gi,'Проблем не виявлено'],
  [/expected/gi,'очікується'],[/warns above/gi,'попередження понад'],
  [/from device statistics/gi,'зі статистики накопичувача'],
  [/below threshold/gi,'нижче порога'],[/threshold/gi,'поріг']
];
const norm = x => String(x ?? '').toLowerCase().trim().replace(/[^a-z0-9]+/g,'_').replace(/^_|_$/g,'');
const esc = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const missing = s => !s || ['unknown','unavailable','none',''].includes(String(s.state).toLowerCase());
const raw = s => missing(s) ? '' : String(s.state);
const num = x => x !== null && x !== undefined && String(x).trim() !== '' && Number.isFinite(Number(x)) ? Number(x) : null;
const fmt = (n,d=1) => n===null ? '—' : new Intl.NumberFormat('uk-UA',{maximumFractionDigits:d}).format(n);
const arr = x => Array.isArray(x) ? x : Object.values(x || {});
function metricKey(e,s) {
  if(s?.attributes?.mountpoint !== undefined && s?.attributes?.fstype !== undefined) return 'disk_usage';
  const candidates = [e.translation_key,e.original_name,e.name,e.entity_id?.split('.')[1],e.unique_id].map(norm);
  const aliases=Object.entries(KEYS).flatMap(([key,vs])=>vs.map(v=>[key,v])).sort((a,b)=>b[1].length-a[1].length);
  for(const c of candidates) {
    for(const [k,v] of aliases) if(c===v || (v!=='state' && c.endsWith('_'+v))) return k;
  }
  if(candidates.some(c=>c.includes('disk_usage') || c.includes('percent_disk_used'))) return 'disk_usage';
  return '';
}
function value(s,key) {
  if(missing(s)) return s?.state==='unavailable'?'Недоступно':'—';
  const str=String(s.state), n=num(str), unit=s.attributes?.unit_of_measurement || '';
  if(n!==null && unit==='B' && ['data_written','data_read','capacity_bytes'].includes(key)) {let u=n>=1e12?[1e12,'ТБ']:n>=1e9?[1e9,'ГБ']:n>=1e6?[1e6,'МБ']:[1,'Б'];return fmt(n/u[0],1)+' '+u[1];}
  if(key==='power_on_hours' && n!==null && ['h','hr','hrs','hours','hour','год'].includes(unit.toLowerCase())) return fmt(n/24,0)+' дн.';
  const texts={ok:'Норма',problem:'Проблема',passed:'Пройдено',failed:'Не пройдено',
    on:'Так',off:'Ні',true:'Так',false:'Ні',yes:'Так',no:'Ні',online:'На зв’язку',
    offline:'Немає зв’язку',connected:'На зв’язку',disconnected:'Немає зв’язку',
    reachable:'На зв’язку',unreachable:'Немає зв’язку',available:'Доступний',
    standby:'Очікування',partial:'Неповні дані',unavailable:'Недоступний',active:'Активний',sleep:'Сон',degraded:'Погіршений',
    faulted:'Несправний',unavail:'Недоступний',removed:'Вилучений',
    suspended:'Призупинений',unsupported:'Не підтримується'};
  if(n===null) return texts[str.toLowerCase()] || str;
  const units={h:'год',hours:'год',d:'дн.',GB:'ГБ',GiB:'ГіБ',TB:'ТБ',TiB:'ТіБ',MB:'МБ',MiB:'МіБ','°C':'°C','°F':'°F'};
  return fmt(n,Number.isInteger(n)?0:2)+(unit==='%'?'%':unit?' '+(units[unit]||unit):'');
}
function translateReason(s) {return TR.reduce((a,[r,t])=>a.replace(r,t),String(s));}
function statusOf(m,agent) {
  const ast=raw(agent?.agent_status).toLowerCase();
  if(agent?.agent_status && (missing(agent.agent_status) || ['offline','disconnected','off','unreachable'].includes(ast))) return 'unknown';
  const a=raw(m.attention_needed).toLowerCase(), h=raw(m.health).toLowerCase(), t=raw(m.smart_status).toLowerCase();
  if(a==='yes'||t==='failed'||h==='problem') return 'bad';
  if(a==='maybe') return 'warn';
  if(a==='unsupported') return 'unsupported';
  if(a==='no') return 'good';
  return 'unknown';
}
function reasonList(m) {
  if(!m.attention_needed || m.attention_needed.state==='unavailable') return [];
  let rr=m.attention_needed.attributes?.reasons;
  if(!Array.isArray(rr)) rr=typeof rr==='string'&&rr.trim()?[rr]:[];
  if(!rr.length && ['maybe','yes'].includes(raw(m.attention_needed).toLowerCase()) && !missing(m.attention_reasons)) rr=[raw(m.attention_reasons)];
  return rr.filter(r=>typeof r==='string'&&r.trim()).map(translateReason);
}
function groupName(d) {return d?.name_by_user || d?.name || d?.model || '';}
function cleanHost(s) {return String(s||'').trim();}
function pathFrom(device,metrics) {
  for(const m of Object.values(metrics)) {
    const a=m?.attributes||{};
    for(const p of [a.device_path,a.path,a.device,a.dev_name,a.device_name]) if(typeof p==='string'&&p.startsWith('/dev/')) return p;
  }
  return [device?.name,device?.model].map(s=>String(s||'').match(/\/dev\/[a-zA-Z0-9_./-]+/)).find(Boolean)?.[0]||'';
}
function collect(states,entities,devices) {
  const ds=new Map(arr(devices).map(d=>[d.id,d]));
  const bins=new Map();
  for(const e of arr(entities)) {
    if(e.platform!=='ozta_smart' || e.disabled_by || !e.device_id) continue;
    if(!e.entity_id?.startsWith('sensor.')&&!e.entity_id?.startsWith('binary_sensor.')) continue;
    const d=ds.get(e.device_id);
    const entry=e.config_entry_id || d?.config_entries?.[0] || d?.via_device_id || e.device_id;
    const bkey=entry+'|'+e.device_id;
    if(!bins.has(bkey)) bins.set(bkey,{id:e.device_id,entry,d,m:{},fs:[],all:[]});
    const b=bins.get(bkey),s=states[e.entity_id]||{entity_id:e.entity_id,state:'unavailable',attributes:{}},k=metricKey(e,s);
    if(k==='disk_usage') b.fs.push({id:e.entity_id,s});
    else if(k && (!b.m[k]||missing(b.m[k]))) b.m[k]=s;
    b.all.push({id:e.entity_id,key:k,s});
  }
  const groups=new Map();
  for(const b of bins.values()) {
    if(!groups.has(b.entry)) groups.set(b.entry,{id:b.entry,name:'',agent:{},drives:[],fs:[],pools:[],device:b.d});
    const g=groups.get(b.entry),m=b.m;
    if(m.agent_status || m.agent_version || (m.os&&!m.attention_needed&&!m.health)) {
      g.name=cleanHost(groupName(b.d));g.agent={...g.agent,...m};
    }
    if(b.fs.length) g.fs.push(...b.fs.map(f=>({...f,device:b.d})));
    if(m.attention_needed || m.health || m.smart_status || m.temperature && (m.power_on_hours||m.wear_leveling_count)) {
      g.drives.push({id:b.id,name:b.d?.name_by_user||b.d?.model||b.d?.name||b.id,
        path:pathFrom(b.d,m),m,all:b.all});
    } else if(m.pool_state) {
      g.pools.push({id:b.id,name:groupName(b.d)||'Пул ZFS',s:m.pool_state});
    }
    if(!g.name && b.d?.via_device_id) g.name=cleanHost(groupName(ds.get(b.d.via_device_id)));
  }
  return [...groups.values()].filter(g=>g.drives.length||g.fs.length||g.pools.length||Object.keys(g.agent).length)
    .map((g,i)=>({...g,name:g.name||cleanHost(groupName(g.device))||'Машина '+(i+1),
      drives:g.drives.map(d=>({...d,status:statusOf(d.m,g.agent)})).sort((a,b)=>a.name.localeCompare(b.name,'uk')),
      fs:g.fs.sort((a,b)=>String(a.s.attributes?.mountpoint).localeCompare(String(b.s.attributes?.mountpoint)))}))
    .sort((a,b)=>a.name.localeCompare(b.name,'uk'));
}
const CSS=`
:host{display:block; color:#213243; font-family:system-ui,-apple-system,"Segoe UI",sans-serif; font-size:14px; color-scheme:light}
*{box-sizing:border-box} button,select{font:inherit} button{cursor:pointer} button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #0e7490;outline-offset:3px}
.shell{background:#f4f7f9;padding:clamp(12px,2.5vw,32px);min-height:400px;border-radius:14px;max-width:1600px;margin:auto}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:22px}
h1,h2,h3,p{margin:0} h1{font-size:clamp(25px,3vw,34px);font-weight:720;letter-spacing:-.6px;line-height:1.2}
h2{font-size:20px} h3{font-size:16px;line-height:1.35;overflow-wrap:anywhere}
.brand{display:flex;gap:13px;align-items:center}.mark{display:grid;place-items:center;width:48px;height:48px;border-radius:13px;background:#075b73;color:white;font-size:19px;font-weight:750;flex-shrink:0}
.muted{color:#64748b;font-size:13px;line-height:1.55}.small{font-size:12px}
.btn{border:1px solid #ccd9e1;background:#fff;color:#214c61;padding:9px 13px;border-radius:8px;font-weight:600}
.btn:hover{background:#eaf4f8}.btn:disabled{opacity:.5;cursor:default}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:12px;margin-bottom:19px}
.tile{background:white;border:1px solid #dce5eb;border-radius:12px;padding:16px;text-align:left;color:#213243;min-width:0}
.tile.active{border:2px solid #17718b;padding:15px;background:#f8fdff}
.tile b{font-size:29px;line-height:1.4;display:block;font-variant-numeric:tabular-nums}
.tile.good b{color:#167344}.tile.warn b{color:#a56b05}.tile.bad b{color:#bc303a}.tile.unknown b{color:#64748b}
.tools{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:16px}
select{max-width:100%;border:1px solid #cbd9e2;border-radius:8px;background:white;color:#213243;padding:9px 12px}
.host{background:white;border:1px solid #dce5eb;border-radius:14px;margin-bottom:15px;overflow:hidden}
.hosthead{display:flex;justify-content:space-between;align-items:center;gap:12px;list-style:none;padding:19px 20px;cursor:pointer}
.hosthead::-webkit-details-marker{display:none}.hosttitle{display:flex;gap:12px;align-items:center;min-width:0}.hosttitle h2{overflow-wrap:anywhere}
.arrow{font-size:21px;color:#66798b;transition:transform .14s;flex-shrink:0}.host[open]>.hosthead .arrow{transform:rotate(90deg)}
.headright{display:flex;gap:7px;flex-wrap:wrap;align-items:center;justify-content:flex-end}
.hostbody{padding:0 20px 20px;border-top:1px solid #e9eff3}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));gap:14px;margin-top:16px}
.drive{border:1px solid #dce5eb;border-radius:11px;padding:16px;min-width:0;background:#fff}
.drive.warn{border-top:3px solid #d79524}.drive.bad{border-top:3px solid #cb4148}.drive.good{border-top:3px solid #299264}.drive.unknown,.drive.unsupported{border-top:3px solid #96a6b5}
.drivehead{display:flex;justify-content:space-between;gap:7px;align-items:start;flex-wrap:wrap;margin-bottom:14px}
.pill{display:inline-flex;align-items:center;gap:5px;background:#edf2f7;color:#536579;border-radius:6px;padding:5px 8px;font-size:12px;font-weight:650;line-height:1.3}
.pill.good{background:#e7f6ed;color:#166b3e}.pill.warn{background:#fff2d9;color:#875506}.pill.bad{background:#fee7e9;color:#a91e2b}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:10px;background:#f5f8fa;border-radius:8px;padding:12px}
.metric span{display:block;font-size:12px;color:#607285;line-height:1.3;margin-bottom:4px}.metric strong{font-size:18px;font-variant-numeric:tabular-nums;font-weight:680;line-height:1.3;overflow-wrap:anywhere}
.reasons{margin-top:13px;padding:10px 12px;border-radius:7px;background:#fff6e7;color:#795108;overflow-wrap:anywhere;line-height:1.55}
.reasons.bad{background:#fff0f1;color:#9a2833}.reasons ul{padding-left:18px;margin:5px 0 0}
.reasons.unknown{background:#f1f5f8;color:#536579}
.detail{margin-top:12px;border-top:1px solid #e8edf2;padding-top:10px}
.detail summary{cursor:pointer;color:#145c73;font-weight:650;font-size:13px}
.data{margin:8px 0 0}.data>div{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px solid #e9eff3;font-size:13px}
.data dt{color:#526578;overflow-wrap:anywhere}.data dd{margin:0;text-align:right;font-weight:600;overflow-wrap:anywhere}
.fs{margin-top:17px}.fs h3{margin-bottom:7px}.fsrow{padding:11px 0;border-top:1px solid #e9eff3}
.fsline{display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px}.track{height:8px;border-radius:9px;background:#e2ebf0;margin-top:8px;overflow:hidden}.fill{height:100%;background:#167e9c}
.foot{color:#64748b;font-size:12px;text-align:right;padding-top:4px}.empty{background:white;padding:20px;border:1px solid #dce5eb;border-radius:10px;line-height:1.6}
@media(max-width:660px){.summary{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.tile{padding:12px}.tile.active{padding:11px}.hosthead{padding:14px 12px}.hostbody{padding:0 12px 12px}.headright .pill{font-size:11px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.drive{padding:13px}.shell{border-radius:0}.mark{width:42px;height:42px}.grid{grid-template-columns:minmax(0,1fr)}}
`;
function pill(status) {const [label,icon]=STATUS[status]||STATUS.unknown;return '<span class="pill '+status+'">'+icon+' '+label+'</span>';}
function metric(d,k){return d.m[k]?'<div class="metric"><span>'+esc(LABELS[k])+'</span><strong>'+esc(value(d.m[k],k))+'</strong></div>':'';}
function renderDrive(d,open) {
  const reasons=reasonList(d.m), showReasons=['warn','bad','unknown','unsupported'].includes(d.status)&&reasons.length;
  const keys=['temperature','power_on_hours','capacity_bytes','wear_leveling_count','data_written','data_read'];
  const diag=Object.entries(d.m).filter(([k])=>LABELS[k]&&!keys.includes(k)&&!['attention_needed','os','pool_state','disk_usage','agent_status','agent_version'].includes(k));
  return '<article class="drive '+d.status+'"><div class="drivehead"><div><h3>'+esc(d.name)+'</h3><div class="muted small">'+esc(d.path)+'</div></div>'+pill(d.status)+'</div>'+
    (keys.some(k=>d.m[k])?'<div class="metrics">'+keys.map(k=>metric(d,k)).join('')+'</div>':'')+
    (showReasons?'<div class="reasons '+d.status+'"><strong>Пояснення стану</strong>'+(reasons.length?'<ul>'+reasons.map(r=>'<li>'+esc(r)+'</li>').join('')+'</ul>':'<div>Деталі не передані сенсором.</div>')+'</div>':'')+
    (d.status==='unknown'?'<div class="reasons unknown">Поточний стан не підтверджено. Показники можуть бути недоступними або застарілими.</div>':'')+
    (diag.length?'<details class="detail" data-detail="'+esc(d.id)+'" '+(open?'open':'')+'><summary>Детальні показники SMART</summary><dl class="data">'+diag.map(([k,s])=>'<div><dt>'+esc(LABELS[k])+'</dt><dd>'+esc(value(s,k))+'</dd></div>').join('')+'</dl></details>':'')+'</article>';
}
function renderFS(f) {
  const a=f.s.attributes||{}, n=missing(f.s)?null:num(f.s.state), total=num(a.total_gib??a.total_gb), used=num(a.used_gib??a.used_gb);
  return '<div class="fsrow"><div class="fsline"><div><strong>'+esc(a.mountpoint||groupName(f.device)||'Розділ')+'</strong> <span class="muted small">'+esc([a.device,a.fstype].filter(Boolean).join(' · '))+'</span></div><strong>'+esc(n!==null?fmt(n)+'%':'—')+
    (total!==null?' <span class="muted small">'+(used!==null?esc(fmt(used))+' / ':'')+esc(fmt(total))+' ГіБ</span>':'')+'</strong></div>'+
    (n!==null?'<div class="track" role="img" aria-label="Заповнено '+esc(fmt(n))+'%"><div class="fill" style="width:'+Math.max(0,Math.min(100,n))+'%"></div></div>':'')+'</div>';
}
class OztaSmartCard extends (globalThis.HTMLElement||class {}) {
  constructor(){super();this.attachShadow({mode:'open'});this.filter='all';this.hostFilter='all';this.closed=new Set();this.openDetails=new Set();}
  setConfig(config){this.config=config||{};this.render();}
  set hass(hass){this._hass=hass;if(!this.loaded&&!this.loading&&!this.error)this.load();else this.render();}
  getCardSize(){return 9;}
  getGridOptions(){return {columns:'full',rows:'auto'};}
  async load(){
    if(!this._hass||this.loading)return;
    this.loading=true;this.error='';this.render();
    try{
      // Read-only registry requests. Do not call services or agent endpoints.
      const [entities,devices]=await Promise.all([
        this._hass.callWS({type:'config/entity_registry/list'}),
        this._hass.callWS({type:'config/device_registry/list'})
      ]);
      if(!Array.isArray(entities)||!Array.isArray(devices)) throw new Error('registry format');
      this.entities=entities;this.devices=devices;this.loaded=true;
    }catch(e){this.error='Не вдалося прочитати реєстри Home Assistant. Відкрийте панель під обліковим записом адміністратора та повторіть спробу.';}
    finally{this.loading=false;this.render();}
  }
  render(){
    if(!this.config||!this._hass)return;
    const groups=this.loaded?collect(this._hass.states||{},this.entities,this.devices):[];
    if(this.hostFilter!=='all'&&!groups.some(g=>g.id===this.hostFilter))this.hostFilter='all';
    const scoped=groups.filter(g=>this.hostFilter==='all'||g.id===this.hostFilter);
    const ds=scoped.flatMap(g=>g.drives), counts={all:ds.length,good:ds.filter(d=>d.status==='good').length,
      warn:ds.filter(d=>d.status==='warn').length,bad:ds.filter(d=>d.status==='bad').length,unknown:ds.filter(d=>['unknown','unsupported'].includes(d.status)).length};
    const matches=d=>this.filter==='all'||(this.filter==='unknown'?['unknown','unsupported'].includes(d.status):d.status===this.filter);
    const panels=scoped.map(g=>{
      const list=g.drives.filter(matches);if(this.filter!=='all'&&!list.length)return '';
      const nbad=g.drives.filter(d=>d.status==='bad').length,nwarn=g.drives.filter(d=>d.status==='warn').length,nunk=g.drives.filter(d=>['unknown','unsupported'].includes(d.status)).length;
      const a=g.agent.agent_status, ast=raw(a).toLowerCase(), online=['online','connected','on','ok','available','reachable'].includes(ast);
      const link=a?'<span class="pill '+(online?'good':'unknown')+'">'+esc(online?'На зв’язку':missing(a)?'Немає даних': ['off','offline','disconnected','unreachable'].includes(ast)?'Немає зв’язку':value(a,'agent_status'))+'</span>':'';
      return '<details class="host" data-host="'+esc(g.id)+'" '+(!this.closed.has(g.id)?'open':'')+'><summary class="hosthead"><div class="hosttitle"><span class="arrow">›</span><div><h2>'+esc(g.name)+'</h2><div class="muted">'+esc([raw(g.agent.os),raw(g.agent.agent_version)?'Агент '+raw(g.agent.agent_version):'',g.drives.length+' накопич.'].filter(Boolean).join(' · '))+'</div></div></div><div class="headright">'+link+
        (nbad?'<span class="pill bad">'+nbad+' критич.</span>':'')+(nwarn?'<span class="pill warn">'+nwarn+' попередж.</span>':'')+(nunk?'<span class="pill unknown">'+nunk+' невідомо</span>':'')+'</div></summary><div class="hostbody">'+
        (list.length?'<div class="grid">'+list.map(d=>renderDrive(d,this.openDetails.has(d.id))).join('')+'</div>':'<p class="muted" style="padding-top:12px">Немає доступних показників накопичувачів.</p>')+
        (this.filter==='all'&&g.fs.length?'<section class="fs"><h3>Файлові системи</h3>'+g.fs.map(renderFS).join('')+'</section>':'')+
        (this.filter==='all'&&g.pools.length?'<section class="fs"><h3>Пули ZFS</h3>'+g.pools.map(p=>'<div class="fsrow">'+esc(p.name)+' — '+esc(value(p.s,'pool_state'))+'</div>').join('')+'</section>':'')+'</div></details>';
    }).join('');
    const title=esc(this.config.title||'Стан накопичувачів');
    const markup='<style>'+CSS+'</style><main class="shell"><header><div class="brand"><div class="mark">OZ</div><div><h1>'+title+'</h1><p class="muted">OZTA SMART · Home Assistant</p></div></div><button class="btn" id="refresh" '+(this.loading?'disabled':'')+'>'+ (this.loading?'Завантаження…':'Оновити список')+'</button></header>'+
      (this.error?'<div class="empty" role="alert">'+esc(this.error)+'</div>':!this.loaded?'<div class="empty">Завантаження реєстрів Home Assistant…</div>':
      groups.length?'<div class="summary">'+[['all','Усі накопичувачі'],['good','У нормі'],['warn','Потребують уваги'],['bad','Критичні'],['unknown','Без даних / SMART']].map(([k,label])=>'<button class="tile '+k+(this.filter===k?' active':'')+'" data-filter="'+k+'" aria-pressed="'+(this.filter===k)+'"><span>'+label+'</span><b>'+counts[k]+'</b></button>').join('')+'</div><div class="tools"><label for="hostfilter">Машина:</label><select id="hostfilter"><option value="all">Усі машини</option>'+groups.map(g=>'<option value="'+esc(g.id)+'" '+(this.hostFilter===g.id?'selected':'')+'>'+esc(g.name)+'</option>').join('')+'</select><span class="muted">Дані з наявних сенсорів OZTA SMART</span></div>'+
      (panels||'<div class="empty">Немає накопичувачів за вибраним фільтром.</div>'):
      '<div class="empty">Не знайдено сенсорів OZTA SMART. Переконайтеся, що інтеграція працює, створені пристрої та доступні їхні сенсори. Натисніть «Оновити список».</div>')+
      '<div class="foot">OZTA SMART '+VERSION+' · лише перегляд</div></main>';
    if(markup===this.previous)return;
    this.previous=markup;this.shadowRoot.innerHTML=markup;
    this.shadowRoot.getElementById('refresh').onclick=()=>this.load();
    this.shadowRoot.getElementById('hostfilter')?.addEventListener('change',e=>{this.hostFilter=e.target.value;this.render();});
    this.shadowRoot.querySelectorAll('[data-filter]').forEach(el=>el.onclick=()=>{this.filter=this.filter===el.dataset.filter?'all':el.dataset.filter;this.render();});
    this.shadowRoot.querySelectorAll('[data-host]').forEach(el=>el.addEventListener('toggle',()=>{if(el.open)this.closed.delete(el.dataset.host);else this.closed.add(el.dataset.host);}));
    this.shadowRoot.querySelectorAll('[data-detail]').forEach(el=>el.addEventListener('toggle',()=>{if(el.open)this.openDetails.add(el.dataset.detail);else this.openDetails.delete(el.dataset.detail);}));
  }
}
if(globalThis.customElements&&!customElements.get('ozta-smart-monitor')) customElements.define('ozta-smart-monitor',OztaSmartCard);
if(globalThis.window){window.customCards=window.customCards||[];if(!window.customCards.some(c=>c.type==='ozta-smart-monitor'))window.customCards.push({type:'ozta-smart-monitor',name:'OZTA SMART',description:'Українська панель стану накопичувачів'});}
export {collect,metricKey,translateReason,statusOf,value,renderDrive,renderFS,OztaSmartCard};
