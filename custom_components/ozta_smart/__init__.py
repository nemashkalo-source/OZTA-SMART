from datetime import timedelta
from pathlib import Path
from homeassistant.components.http import StaticPathConfig
import logging
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator,UpdateFailed
from .api import Client,AgentError,AuthError
from .const import DOMAIN,PLATFORMS

_LOGGER=logging.getLogger(__name__)

async def async_setup(hass,config):
    path=Path(__file__).parent/"www"/"ozta-smart-monitor.js"
    await hass.http.async_register_static_paths([
        StaticPathConfig("/ozta_smart/ozta-smart-monitor.js",str(path),False)
    ])
    return True

async def async_setup_entry(hass,entry):
    client=Client(async_get_clientsession(hass),entry.data)
    async def update():
        try:
            data=await client.read()
            if data["host_id"]!=entry.unique_id: raise UpdateFailed("Ідентифікатор агента змінився")
            return data
        except AuthError as exc: raise ConfigEntryAuthFailed("Токен агента не прийнято") from exc
        except AgentError as exc: raise UpdateFailed("Агент OZTA SMART недоступний") from exc
    coordinator=DataUpdateCoordinator(hass,_LOGGER,config_entry=entry,name="OZTA SMART "+entry.title,
          update_method=update,update_interval=timedelta(seconds=60))
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN,{})[entry.entry_id]=coordinator
    await hass.config_entries.async_forward_entry_setups(entry,PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True

async def _options_updated(hass,entry):
    await hass.config_entries.async_reload(entry.entry_id)

async def async_unload_entry(hass,entry):
    if await hass.config_entries.async_unload_platforms(entry,PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id,None)
        return True
    return False
