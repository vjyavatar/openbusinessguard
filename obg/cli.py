"""Common CLI across standalone components."""
import sys
def main():
    command=sys.argv[1] if len(sys.argv)>1 else ""
    if command in ("gateway","mcp","doctor","resilience","sync","settlement-sync","scenarios","operations-sync","bank-sync","pilot","notify","native-sync","harness","schedule","ecommerce-sim"):
        if command=="schedule":from .schedule import main as run
        elif command=="harness":from .harness import main as run
        elif command=="native-sync":from .native_sync import main as run
        elif command=="pilot":from .pilot import main as run
        elif command=="notify":from .notifications import main as run
        elif command=="gateway":from .gateway import main as run
        elif command=="mcp":from .mcp_server import main as run
        elif command=="doctor":from .doctor import main as run
        elif command=="sync":from .sync import main as run
        elif command=="settlement-sync":from .settlement_sync import main as run
        elif command=="bank-sync":from .bank_import import main as run
        elif command=="operations-sync":from .operations import main as run
        elif command=="scenarios":from .scenarios import main as run
        elif command=="ecommerce-sim":from .ecommerce_sim import main as run
        else:from .resilience import main as run
        return run(sys.argv[2:])
    from .server import main as run
    return run()
