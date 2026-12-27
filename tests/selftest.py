"""Run from the unpacked release: python3 tests/selftest.py (aiohttp required for TLS client test)."""
import asyncio,hashlib,importlib.util,json,ssl,subprocess,sys,tempfile,threading,time,types,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parent.parent
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
agent=load("ozta_agent",ROOT/"linux/agent.py")
pkg=types.ModuleType("ozta_test")
pkg.__path__=[str(ROOT/"custom_components/ozta_smart")]
sys.modules["ozta_test"]=pkg
from ozta_test.protocol import severity,validate_snapshot,ProtocolError,private_ip,clean_fingerprint,local_hostname
CFG={"host_id":"1"*32,"name":"OMV","token":"a"*64,"interval":300,"local":True}
ATA={"model_name":"Example HDD","serial_number":"not-transmitted","rotation_rate":5400,
     "smart_status":{"passed":True},"temperature":{"current":28},
     "power_on_time":{"hours":9624},"logical_block_size":512,
     "user_capacity":{"bytes":500107862016},
     "ata_smart_attributes":{"table":[{"id":5,"raw":{"value":0}},{"id":196,"raw":{"value":7435}},{"id":188,"raw":{"value":103}}]}}
NVME={"model_name":"Test NVMe","serial_number":"private","device":{"protocol":"NVMe"},
      "smart_status":{"passed":True},"nvme_smart_health_information_log":{"temperature":40,"percentage_used":22,
      "data_units_written":1000000,"data_units_read":2000000,"available_spare":100,"available_spare_threshold":10,"media_errors":0,"critical_warning":0}}
def disk(j=ATA,rc=0,kind="ata"):
    return agent.parse_disk(j,rc,"/dev/sda",kind)
def snap(disks=None):
    return {"protocol":1,"host_id":"1"*32,"name":"OMV","version":"0.2.1","os":"Linux",
            "generated_at":int(time.time()),"interval":300,"disks":disks if disks is not None else [disk()],"filesystems":[]}
class Tests(unittest.TestCase):
    def test_ata(self):
        d=disk();self.assertEqual(d["kind"],"hdd");self.assertEqual(severity(d,{})[0],"maybe")
        self.assertEqual(d["metrics"]["command_timeout"],103);self.assertEqual(d["metrics"]["power_on_hours"],9624)
        self.assertNotIn("not-transmitted",json.dumps(d))
        self.assertEqual(severity(d,{"command_timeout_warning":1000})[0],"maybe") # reallocation events independent
    def test_nvme(self):
        d=disk(NVME,0,"nvme");self.assertEqual(d["kind"],"nvme")
        self.assertEqual(d["metrics"]["data_written_bytes"],512000000000)
        self.assertEqual(d["metrics"]["wear_leveling_count"],22)
        self.assertEqual(severity(d,{})[0],"no")
        d["metrics"]["media_errors"]=1;self.assertEqual(severity(d,{})[0],"yes")
    def test_missing_and_faults(self):
        for j,rc in [({},255),({"smartctl":{"messages":[{"string":"Device is in STANDBY mode"}]}},3)]:
            d=disk(j,rc);self.assertEqual(severity(d,{})[0],"unknown");self.assertFalse(d["metrics"])
        d=disk({"smart_status":{"passed":True}},4);self.assertEqual(severity(d,{})[0],"maybe")
        d=disk({"smart_status":{"passed":False}},8);self.assertEqual(severity(d,{})[0],"yes")
        d=disk({"device":{"protocol":"SCSI"}},0);self.assertEqual(severity(d,{})[0],"unsupported")
        self.assertNotIn("wear_leveling_count",disk({"ata_smart_attributes":{"table":[{"id":177,"raw":{"value":123}}]}})["metrics"])
    def test_stable_ids(self):
        self.assertEqual(disk()["id"],agent.parse_disk(ATA,0,"/dev/sdz","ata")["id"])
        self.assertNotEqual(disk()["id"],disk({**ATA,"serial_number":"other"})["id"])
    def test_scan(self):
        sc=agent.Collector(CFG)
        with patch.object(agent,"run_smart",side_effect=[({"devices":[{"name":"/dev/sda","type":"ata"},{"name":"../../etc/passwd","type":"ata"}]},0),(ATA,0)]) as m:
            s=sc.scan();self.assertEqual(len(s["disks"]),1);self.assertEqual(s["filesystems"],[])
            args=m.call_args_list[1].args[0];self.assertEqual(args,["-a","-j","-d","ata","-n","standby,3","/dev/sda"])
        with patch.object(agent,"run_smart",side_effect=[({"devices":[{"name":"/dev/sda","type":"ata"}]},0),({"power_mode":"STANDBY"},3)]):
            sleeping=sc.scan()["disks"][0];self.assertEqual(sleeping["id"],s["disks"][0]["id"]);self.assertEqual(sleeping["read_status"],"standby")
        with patch.object(agent,"run_smart",return_value=({},255)):
            with self.assertRaises(RuntimeError):sc.scan()
    def test_contract(self):
        validate_snapshot(snap())
        bad=snap();bad["generated_at"]-=20000
        with self.assertRaises(ProtocolError):validate_snapshot(bad)
        bad=snap();bad["disks"].append(bad["disks"][0])
        with self.assertRaises(ProtocolError):validate_snapshot(bad)
        self.assertEqual(private_ip("192.168.1.10"),"192.168.1.10")
        self.assertEqual(local_hostname("a1b2c3d4-ozta-smart-agent"),"a1b2c3d4-ozta-smart-agent")
        for bad in ("localhost","192.168.1.10","https://a1b2c3d4-ozta-smart-agent","other-service"):
            with self.assertRaises(ValueError):local_hostname(bad)
        for ip in ("127.0.0.1","8.8.8.8","0.0.0.0","example.org"):
            with self.assertRaises(ValueError):private_ip(ip)
        with self.assertRaises(ValueError):clean_fingerprint("not-a-fingerprint")
    def test_http(self):
        c=agent.Collector(CFG);c.snapshot=snap()
        s=agent.Server(("127.0.0.1",0),c,CFG)
        t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
        root=f"http://127.0.0.1:{s.server_port}"
        try:
            req=Request(root+"/v1/snapshot",headers={"Authorization":"Bearer "+CFG["token"]})
            self.assertEqual(json.load(urlopen(req,timeout=3))["protocol"],1)
            for path,header,method,code in [("/v1/snapshot","wrong","GET",401),("/v1/snapshot",CFG["token"],"POST",405),("/other",CFG["token"],"GET",404)]:
                with self.assertRaises(HTTPError) as e:urlopen(Request(root+path,headers={"Authorization":"Bearer "+header},method=method),timeout=3)
                self.assertEqual(e.exception.code,code)
            c.snapshot=None
            with self.assertRaises(HTTPError) as e:urlopen(req,timeout=3)
            self.assertEqual(e.exception.code,503)
        finally:s.shutdown();s.server_close();t.join(timeout=3)
    def test_tls(self):
        import aiohttp
        from ozta_test.api import Client,CertError,AuthError
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);crt=p/"cert";key=p/"key"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=OZTA test",
                            "-keyout",str(key),"-out",str(crt)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(crt,key)
            c=agent.Collector(CFG);c.snapshot=snap()
            s=agent.Server(("127.0.0.1",0),c,CFG,ctx)
            t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
            fp=hashlib.sha256(ssl.PEM_cert_to_DER_cert(crt.read_text())).hexdigest()
            async def test():
                async with aiohttp.ClientSession() as session:
                    cfg={"mode":"remote","host":"192.168.1.10","port":s.server_port,"fingerprint":fp,"token":CFG["token"]}
                    client=Client(session,cfg);client.url=f"https://127.0.0.1:{s.server_port}/v1/snapshot"
                    self.assertEqual((await client.read())["host_id"],CFG["host_id"])
                    wrong=Client(session,{**cfg,"fingerprint":"0"*64});wrong.url=client.url
                    with self.assertRaises(CertError):await wrong.read()
                    wrong=Client(session,{**cfg,"token":"b"*64});wrong.url=client.url
                    with self.assertRaises(AuthError):await wrong.read()
            try:asyncio.run(test())
            finally:s.shutdown();s.server_close();t.join(timeout=3)
if __name__=="__main__":
    r=unittest.main(verbosity=2,exit=False).result
    if r.wasSuccessful():print("ALL OZTA SMART 0.2.1 OFFLINE SELFTESTS PASSED")
    sys.exit(not r.wasSuccessful())
