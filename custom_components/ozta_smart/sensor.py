from homeassistant.components.sensor import SensorEntity,SensorDeviceClass,SensorStateClass
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN
from .protocol import severity

NUMBER_KEYS={
    "temperature":("°C","temperature","measurement"),
    "power_on_hours":("h",None,None),
    "capacity_bytes":("B","data_size",None),
    "wear_leveling_count":("%",None,"measurement"),
    "reallocated_sector_count":(None,None,None),
    "reported_uncorrectable_errors":(None,None,None),
    "offline_uncorrectable":(None,None,None),
    "reallocated_event_count":(None,None,None),
    "current_pending_sector_count":(None,None,None),
    "power_cycle_count":(None,None,None),
    "spin_retry_count":(None,None,None),
    "command_timeout":(None,None,None),
    "available_spare":("%",None,"measurement"),
    "available_spare_threshold":("%",None,None),
    "unsafe_shutdowns":(None,None,None),
    "critical_warning":(None,None,None),
    "media_errors":(None,None,None),
    "data_written_bytes":("B","data_size",None),
    "data_read_bytes":("B","data_size",None),
}
ENUMS={"attention_needed":["no","maybe","yes","unsupported","unknown"],
       "smart_status":["passed","failed"],
       "read_status":["ok","standby","unsupported","partial","unavailable"],
       "agent_status":["online"]}

def host_info(entry):
    return DeviceInfo(identifiers={(DOMAIN,entry.unique_id)},name=entry.title,manufacturer="OZTA",model="SMART Agent")

def child_info(entry,item,kind):
    return DeviceInfo(identifiers={(DOMAIN,entry.unique_id+"_"+kind+"_"+item["id"])},
        name=item["model"] if kind=="disk" else entry.title+" — "+item["mountpoint"],
        model=item["model"] if kind=="disk" else item["fstype"],via_device=(DOMAIN,entry.unique_id))

class OztaSensor(CoordinatorEntity,SensorEntity):
    _attr_has_entity_name=True
    def __init__(self, coordinator, entry, kind, item, key):
        super().__init__(coordinator)
        self.entry=entry;self.kind=kind;self.item_id=item["id"] if item else "";self.key=key
        self._attr_unique_id=f"{entry.unique_id}_{kind}_{self.item_id}_{key}"
        self._attr_translation_key=key
        self._attr_device_info=host_info(entry) if kind=="host" else child_info(entry,item,kind)
        if key in ENUMS:
            self._attr_device_class=SensorDeviceClass.ENUM;self._attr_options=ENUMS[key]
        if key in NUMBER_KEYS:
            unit,device_class,state_class=NUMBER_KEYS[key]
            self._attr_native_unit_of_measurement=unit
            if device_class:self._attr_device_class=SensorDeviceClass(device_class)
            if state_class:self._attr_state_class=SensorStateClass(state_class)
        if kind=="fs":
            self._attr_native_unit_of_measurement="%";self._attr_state_class=SensorStateClass.MEASUREMENT
    def item(self):
        if self.kind=="host":return self.coordinator.data
        key="disks" if self.kind=="disk" else "filesystems"
        return next((x for x in self.coordinator.data.get(key,[]) if x["id"]==self.item_id),None)
    @property
    def available(self):
        return super().available and self.item() is not None
    @property
    def native_value(self):
        x=self.item()
        if not x:return None
        if self.kind=="host":
            if self.key=="agent_status":return "online"
            return x.get("version" if self.key=="agent_version" else "os")
        if self.kind=="fs":return x["percent"]
        if self.key=="attention_needed":return severity(x,self.entry.options)[0]
        if self.key=="read_status":return x["read_status"]
        return x["metrics"].get(self.key)
    @property
    def extra_state_attributes(self):
        x=self.item()
        if not x:return {}
        if self.kind=="fs":
            return {"mountpoint":x["mountpoint"],"device":x["device"],"fstype":x["fstype"],
                    **{k.replace("_bytes","_gib"):round(x[k]/(1024**3),2) for k in ("total_bytes","used_bytes","available_bytes")}}
        if self.kind=="disk" and self.key=="attention_needed":
            return {"reasons":severity(x,self.entry.options)[1],"device_path":x["path"],"media_type":x["kind"],
                    "read_status":x["read_status"]}
        return {}

async def async_setup_entry(hass,entry,async_add_entities):
    c=hass.data[DOMAIN][entry.entry_id];known=set()
    def sync():
        new=[]
        def add(kind,item,key):
            ident=(kind,item["id"] if item else "",key)
            if ident not in known:
                known.add(ident);new.append(OztaSensor(c,entry,kind,item,key))
        for k in ("agent_status","agent_version","os"):add("host",None,k)
        for d in c.data.get("disks",[]):
            for k in ("attention_needed","read_status"):add("disk",d,k)
            for k in ("smart_status",*NUMBER_KEYS):
                if k in d["metrics"]:add("disk",d,k)
        for f in c.data.get("filesystems",[]):add("fs",f,"disk_usage")
        if new:async_add_entities(new)
    sync()
    entry.async_on_unload(c.async_add_listener(sync))
