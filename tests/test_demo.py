import json,re,tempfile,threading,unittest
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from obg.engine import Engine
from obg.demo import seed
from obg.server import make_server

class DemoIntegration(unittest.TestCase):
    def test_demo_recovery_and_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine=Engine(Path(tmp)/"demo.sqlite3")
            seed(engine)
            server,stop=make_server(engine,0,True)
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            base=f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(base) as r:
                    html=r.read().decode()
                    self.assertIn("OpenBusinessGuard",html)
                    self.assertNotIn("__TOKEN__",html)
                    token=re.search(r'const token="([^"]+)"',html).group(1)
                    self.assertEqual(r.headers["X-Frame-Options"],"DENY")
                def call(path,body=None):
                    req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                                headers={"X-UI-Token":token,"Content-Type":"application/json"})
                    with urlopen(req) as r:return json.loads(r.read())
                state=call("/api/status")
                self.assertTrue(state["demo"])
                self.assertEqual(len(state["incidents"]),4)
                self.assertEqual(sum(i["severity"]=="high" for i in state["incidents"]),3)
                id="missing_order:ORD-1042"
                self.assertTrue(call("/api/review",{"id":id})["reviewed"])
                audited=call("/api/details?id="+id)["audit"]
                self.assertEqual(audited[-1]["action"],"reviewed")
                state=call("/api/demo/recovery",{})
                self.assertEqual(next(i for i in state["incidents"] if i["id"]==id)["state"],"resolved")
                self.assertEqual(call("/api/details?id="+id)["audit"][-1]["action"],"resolved")
                call("/api/demo/recovery",{}) # replay is idempotent
                self.assertEqual(len(call("/api/details?id="+id)["audit"]),3)
                with self.assertRaises(HTTPError) as ex:call("/api/events",{})
                self.assertEqual(ex.exception.code,401)
            finally:
                stop.set();server.shutdown();server.server_close();t.join()
