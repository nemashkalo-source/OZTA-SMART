from homeassistant.components.binary_sensor import BinarySensorEntity,BinarySensorDeviceClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN
from .protocol import severity
from .sensor import child_info

class DiskProblem(CoordinatorEntity,BinarySensorEntity):
    _attr_has_entity_name=True
    _attr_device_class=BinarySensorDeviceClass.PROBLEM
    _attr_translation_key="problem"
    def __init__(self,c,entry,d):
        super().__init__(c);self.entry=entry;self.disk_id=d["id"]
        self._attr_unique_id=entry.unique_id+"_disk_"+d["id"]+"_problem"
        self._attr_device_info=child_info(entry,d,"disk")
    def disk(self):
        return next((x for x in self.coordinator.data.get("disks",[]) if x["id"]==self.disk_id),None)
    @property
    def available(self):
        return super().available and self.disk() is not None and severity(self.disk(),self.entry.options)[0] in ("no","maybe","yes")
    @property
    def is_on(self):
        d=self.disk();return None if d is None else severity(d,self.entry.options)[0] in ("maybe","yes")

async def async_setup_entry(hass,entry,async_add_entities):
    c=hass.data[DOMAIN][entry.entry_id];known=set()
    def sync():
        new=[]
        for d in c.data.get("disks",[]):
            if d["id"] not in known:
                known.add(d["id"]);new.append(DiskProblem(c,entry,d))
        if new:async_add_entities(new)
    sync()
    entry.async_on_unload(c.async_add_listener(sync))
