"""Local single-business onboarding; no external credentials requested or transmitted."""
import argparse,json,os,secrets,stat,sys
from pathlib import Path
from .engine import Engine
from .control import bind_mode,mode_of
from .notifications import health,routes_from_env

def init(directory):
    directory=Path(directory).expanduser().absolute()
    if directory.exists() or directory.is_symlink():raise ValueError("Choose a new directory; existing directories are never overwritten")
    directory.mkdir(mode=0o700,parents=True)
    try:
        config={"schema":1,"api_key":secrets.token_urlsafe(32),"recovery_key":secrets.token_urlsafe(32)}
        fd=os.open(directory/"pilot.json",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w") as f:json.dump(config,f,indent=2)
        # Create database with restrictive permissions BEFORE SQLite opens it.
        fd=os.open(directory/"business.sqlite3",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
        e=Engine(directory/"business.sqlite3");bind_mode(e,"live")
        return directory
    except Exception:raise RuntimeError("Initialization incomplete; inspect the new directory and choose a different path") from None

def load(directory):
    directory=Path(directory).expanduser().absolute()
    file=directory/"pilot.json";db=directory/"business.sqlite3"
    if directory.is_symlink() or file.is_symlink() or db.is_symlink() or not file.is_file() or not db.is_file():raise ValueError("Valid existing pilot directory required")
    if os.name=="posix" and any(stat.S_IMODE(x.stat().st_mode)&0o077 for x in (directory,file,db)):raise ValueError("Pilot directory, keys and database must not permit group/other access")
    try:c=json.loads(file.read_text())
    except (ValueError,OSError):raise ValueError("Invalid pilot configuration") from None
    if not isinstance(c,dict) or set(c)!={"schema","api_key","recovery_key"} or type(c["schema"]) is not int or c["schema"]!=1 or any(not isinstance(c[k],str) or len(c[k])<24 for k in ("api_key","recovery_key")) or c["api_key"]==c["recovery_key"]:raise ValueError("Invalid pilot configuration")
    engine=Engine(db)
    if mode_of(engine)!="live":raise ValueError("Pilot database is not marked live")
    return c,engine

def readiness(engine,env=None):
    env=os.environ if env is None else env
    view=engine.scan();sources=view["sources"]
    try:notify=[r.kind for r in routes_from_env(env)];notify_valid=True
    except ValueError:notify=[];notify_valid=False
    return {"local_db":"ready","data_events":view["events"],"stripe_signing_config_present":bool(env.get("OBG_STRIPE_WEBHOOK_SECRET")),
            "shopify_signing_config_present":bool(env.get("OBG_SHOPIFY_WEBHOOK_SECRET") and env.get("OBG_SHOPIFY_SHOP")),
            "woo_read_config_present":all(bool(env.get(k)) for k in ("OBG_WOO_ORIGIN","OBG_WOO_READ_KEY","OBG_WOO_READ_SECRET")),
            "xero_read_config_present":all(bool(env.get(k)) for k in ("OBG_XERO_TENANT_ID","OBG_XERO_READ_TOKEN")),
            "trusted_coverage_current":{k:v["coverage_fresh"] for k,v in sources.items()},
            "notification_configuration_valid":notify_valid,"notification_routes_configured":notify,
            "notification_delivery":health(engine),"live_provider_certified":False}

def main(argv=None):
    p=argparse.ArgumentParser(description="Initialize and operate a local OpenBusinessGuard pilot")
    p.add_argument("action",choices=("init","start","check","notify","gateway"))
    p.add_argument("--directory",default=str(Path.home()/".openbusinessguard"/"pilot"))
    p.add_argument("--port",type=int,default=None);p.add_argument("--repeat",action="store_true");p.add_argument("--include-existing",action="store_true")
    a=p.parse_args(argv)
    try:
        if a.action=="init":
            d=init(a.directory);print(f"Pilot initialized at {d}\nStart: openbusinessguard pilot start --directory \"{d}\"\nKeep pilot.json private. No external provider has been contacted.");return
        c,e=load(a.directory)
        if a.action=="check":print(json.dumps(readiness(e),indent=2));return
        if a.action=="notify":
            from .notifications import main as notify
            return notify(["--db",e.path]+(["--repeat"] if a.repeat else [])+(["--include-existing"] if a.include_existing else []))
        if a.action=="gateway":
            from .gateway import main as gateway
            return gateway(["--db",e.path,"--port",str(8788 if a.port is None else a.port)])
        from .server import make_server
        server,stop=make_server(e,8787 if a.port is None else a.port,False,c["api_key"],os.environ.get("OBG_OLLAMA_MODEL"),c["recovery_key"])
        print(f"Local pilot: http://127.0.0.1:{server.server_port} (live ingestion; provider validation pending)",flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:stop.set();server.server_close()
    except (ValueError,RuntimeError,OSError) as exc:p.error(str(exc))
