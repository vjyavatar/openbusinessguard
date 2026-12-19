import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from obg.engine import Engine
from obg.server import make_server

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.e=Engine(Path(self.tmp.name)/"live.sqlite")
        self.server,self.stop=make_server(self.e,0,False,"test-secret-1234567890123456")
        self.base="http://127.0.0.1:"+str(self.server.server_port)
        self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start()
        self.token=re.search(r'const token="([^"]+)"',urlopen(self.base).read().decode()).group(1)
    def tearDown(self):
        self.stop.set();self.server.shutdown();self.server.server_close();self.t.join();self.tmp.cleanup()
    def call(self,path,body=None,headers=None):
        headers=headers or {}
        if body is not None:headers={"Content-Type":"application/json",**headers}
        req=Request(self.base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        try:
            with urlopen(req) as r:return r.status,json.loads(r.read())
        except HTTPError as e:return e.code,json.loads(e.read())
    def test_status_requires_token(self):self.assertEqual(self.call("/api/status")[0],401)
    def test_status(self):self.assertEqual(self.call("/api/status",headers={"X-UI-Token":self.token})[0],200)
    def test_event_auth(self):self.assertEqual(self.call("/api/events",{})[0],401)
    def test_bad_event(self):self.assertEqual(self.call("/api/events",{},{"X-API-Key":"test-secret-1234567890123456"})[0],400)
    def test_ingest(self):
        event=dict(id="p",kind="payment.succeeded",source="payments",ref="r",object_id="p",amount=150,currency="USD")
        h={"X-API-Key":"test-secret-1234567890123456"}
        self.assertEqual(self.call("/api/events",event,h)[0],201)
        self.assertEqual(self.call("/api/events",event,h)[0],200)
    def test_demo_disabled(self):self.assertEqual(self.call("/api/demo",{},{"X-UI-Token":self.token})[0],404)
    def test_origin_rejected(self):self.assertEqual(self.call("/api/review",{},{"X-UI-Token":self.token,"Origin":"https://evil.example"})[0],403)
    def test_bad_host(self):self.assertEqual(self.call("/api/status",headers={"Host":"evil.example","X-UI-Token":self.token})[0],403)
    def test_model_unconfigured(self):self.assertEqual(self.call("/api/investigate",{"id":"missing"},{"X-UI-Token":self.token})[0],400)
