"""Authenticated read-only agent client. Remote HTTPS uses exact cert pin."""
import asyncio
import json
import aiohttp
from .protocol import clean_fingerprint, private_ip, local_hostname, validate_token, validate_snapshot, ProtocolError
from .const import LOCAL_HOST, PORT

class AgentError(Exception): pass
class AuthError(AgentError): pass
class CertError(AgentError): pass
class NotReady(AgentError): pass

class Client:
    def __init__(self, session, data):
        self.session=session
        self.token=validate_token(data["token"])
        if data["mode"]=="local":
            host=local_hostname(data.get("host",LOCAL_HOST))
            self.url=f"http://{host}:{PORT}/v1/snapshot"
            self.ssl=True
        elif data["mode"]=="remote":
            host=private_ip(data["host"]); port=int(data.get("port",PORT))
            if not 1<=port<=65535: raise ValueError("port")
            self.url=f"https://{host}:{port}/v1/snapshot"
            self.ssl=aiohttp.Fingerprint(bytes.fromhex(clean_fingerprint(data["fingerprint"])))
        else: raise ValueError("mode")
    async def read(self):
        try:
            async with self.session.get(self.url,headers={"Authorization":"Bearer "+self.token},
                  ssl=self.ssl,allow_redirects=False,timeout=aiohttp.ClientTimeout(total=15)) as response:
                if response.status in (401,403): raise AuthError()
                if response.status==503: raise NotReady()
                if response.status!=200: raise AgentError("HTTP")
                chunks=[]; n=0
                async for chunk in response.content.iter_chunked(65536):
                    n+=len(chunk)
                    if n>2*1024*1024: raise AgentError("too_large")
                    chunks.append(chunk)
                return validate_snapshot(json.loads(b"".join(chunks)))
        except aiohttp.ServerFingerprintMismatch as err: raise CertError() from err
        except (aiohttp.ClientError,asyncio.TimeoutError,ValueError,ProtocolError) as err:
            raise AgentError("connection_or_protocol") from err
