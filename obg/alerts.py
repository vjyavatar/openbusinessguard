"""Durable local incident alert outbox. Consumers are authorized local integrations."""
import json,time
from contextlib import closing

class Alerts:
    def __init__(self,engine):
        self.e=engine
        with closing(engine.db()) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY,audit_seq INTEGER UNIQUE NOT NULL,
                incident_id TEXT NOT NULL,kind TEXT NOT NULL,created INTEGER NOT NULL,acked INTEGER)""")
    def sync(self):
        with closing(self.e.db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT OR IGNORE INTO alerts(audit_seq,incident_id,kind,created)
                SELECT seq,incident_id,action,at FROM audit WHERE action IN ('detected','reopened','resolved','refund_escalated')""")
    def list(self):
        self.sync()
        with closing(self.e.db()) as db:
            return [dict(r) for r in db.execute("SELECT id,incident_id,kind,created FROM alerts WHERE acked IS NULL ORDER BY id LIMIT 100")]
    def ack(self,ident):
        if type(ident) is not int:raise ValueError("Integer alert id required")
        with closing(self.e.db()) as db,db:
            return bool(db.execute("UPDATE alerts SET acked=? WHERE id=? AND acked IS NULL",(int(time.time()),ident)).rowcount)
