import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector,TextSelectorConfig,TextSelectorType
from .const import DOMAIN,PORT,DEFAULTS,LOCAL_HOST
from .protocol import clean_fingerprint,private_ip,local_hostname,validate_token
from .api import Client,AuthError,CertError,NotReady,AgentError

SECRET=TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

class OztaSmartConfigFlow(config_entries.ConfigFlow,domain=DOMAIN):
    VERSION=1
    async def async_step_user(self,user_input=None):
        return self.async_show_menu(step_id="user",menu_options=["local","remote"])

    async def _connect(self,mode,user_input,step_id,existing=None):
        errors={}
        if user_input is not None:
            try:
                data={**user_input,"mode":mode,"token":validate_token(user_input["token"])}
                name=data.get("name","").strip()
                if not name or len(name)>80:raise ValueError("name")
                data["name"]=name
                if mode=="remote":
                    data["host"]=private_ip(data["host"])
                    data["fingerprint"]=clean_fingerprint(data["fingerprint"])
                else:
                    data["host"]=local_hostname(data.get("host",LOCAL_HOST))
                snap=await Client(async_get_clientsession(self.hass),data).read()
                if existing:
                    if existing.unique_id!=snap["host_id"]: errors["base"]="wrong_agent"
                    else:
                        return self.async_update_reload_and_abort(existing,data_updates=data,title=name)
                else:
                    await self.async_set_unique_id(snap["host_id"])
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=name,data=data)
            except AuthError:errors["base"]="invalid_auth"
            except CertError:errors["base"]="invalid_certificate"
            except NotReady:errors["base"]="not_ready"
            except AgentError:errors["base"]="cannot_connect"
            except (ValueError,KeyError):errors["base"]="invalid_input"
        old=existing.data if existing else {}
        defaults={**old,**(user_input or {})}
        schema={vol.Required("name",default=defaults.get("name","HAOS" if mode=="local" else "SERVER")):str,
                vol.Required("token"):SECRET}
        if mode=="remote":
            schema[vol.Required("host",default=defaults.get("host",""))]=str
            schema[vol.Required("port",default=defaults.get("port",PORT))]=vol.All(vol.Coerce(int),vol.Range(min=1,max=65535))
            schema[vol.Required("fingerprint")]=str
        else:
            schema[vol.Required("host",default=defaults.get("host",LOCAL_HOST))]=str
        return self.async_show_form(step_id=step_id,data_schema=vol.Schema(schema),errors=errors)

    async def async_step_local(self,user_input=None):return await self._connect("local",user_input,"local")
    async def async_step_remote(self,user_input=None):return await self._connect("remote",user_input,"remote")

    async def async_step_reconfigure(self,user_input=None):
        entry=self._get_reconfigure_entry()
        return await self._connect(entry.data["mode"],user_input,"reconfigure",entry)
    async def async_step_reauth(self,entry_data):
        return await self.async_step_reauth_confirm()
    async def async_step_reauth_confirm(self,user_input=None):
        entry=self._get_reauth_entry()
        return await self._connect(entry.data["mode"],user_input,"reauth_confirm",entry)
    @staticmethod
    def async_get_options_flow(config_entry):
        return OztaOptions()

class OztaOptions(config_entries.OptionsFlow):
    async def async_step_init(self,user_input=None):
        if user_input is not None:return self.async_create_entry(title="",data=user_input)
        values={**DEFAULTS,**self.config_entry.options}
        schema=vol.Schema({vol.Required("temperature_warning",default=values["temperature_warning"]):vol.All(vol.Coerce(int),vol.Range(min=30,max=100)),
            vol.Required("wear_warning",default=values["wear_warning"]):vol.All(vol.Coerce(int),vol.Range(min=50,max=100)),
            vol.Required("command_timeout_warning",default=values["command_timeout_warning"]):vol.All(vol.Coerce(int),vol.Range(min=0,max=1000000000))})
        return self.async_show_form(step_id="init",data_schema=schema)
