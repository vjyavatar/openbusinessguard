"""Minimal Python integration SDK (no AI or third-party dependency required)."""
import json
import urllib.request
import urllib.parse
import uuid
class Client:
    def __init__(self,key,port=8787):
        if not isinstance(port,int) or not 1<=port<=65535:raise ValueError("Invalid port")
        if not key:raise ValueError("Ingestion key required")
        self.base=f"http://127.0.0.1:{port}";self.key=key
    def send(self,event):
        return self._post("/api/events",event)
    def settlement(self, record):
        """Submit a normalized trusted settlement snapshot (see SETTLEMENT.md)."""
        return self._post("/api/settlement",record)
    def settlement_batch(self, records):
        """Atomically submit a collection of normalized settlement snapshots."""
        return self._post("/api/settlement",records)
    def operations(self, record):
        """Submit an authoritative normalized operational snapshot."""
        return self._post("/api/operations",record)
    def operations_batch(self, records):
        return self._post("/api/operations",records)
    def _post(self,path,event):
        req=urllib.request.Request(self.base+path,data=json.dumps(event).encode(),
             headers={"Content-Type":"application/json","X-API-Key":self.key})
        with urllib.request.urlopen(req,timeout=15) as r:return json.load(r)
    def heartbeat(self,source,delivery_id=None):
        """Report connector liveness only; does not establish absence coverage."""
        return self.send(dict(id=delivery_id or uuid.uuid4().hex,kind="source.heartbeat",source=source,ref=source,object_id=source))

    def coverage(self,source,covered_through,delivery_id=None):
        """Assert complete authoritative source coverage through an explicit Unix cutoff.
        Call only after all records from the complete snapshot have been accepted.
        """
        if type(covered_through) is not int:raise ValueError("Integer cutoff required")
        return self.send(dict(id=delivery_id or uuid.uuid4().hex,kind="source.coverage",
                              source=source,ref=source,object_id=source,occurred=covered_through))
