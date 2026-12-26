"""Actual rendered browser smoke test. CI installs Chromium; no production provider contact."""
import tempfile,threading,os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from obg.engine import Engine
from obg.server import make_server
from obg.demo import seed
with tempfile.TemporaryDirectory() as tmp:
    engine=Engine(Path(tmp)/"qa.sqlite3");seed(engine);server,stop=make_server(engine,0,True)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=os.environ.get("OBG_QA_CHROMIUM"))
            page=browser.new_page(viewport={"width":1440,"height":900})
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}",wait_until="networkidle")
            expect(page.locator("#open")).to_have_text("4")
            expect(page.locator("#impact")).to_contain_text("4 unresolved")
            expect(page.locator("#impact")).to_contain_text("largest observed amount")
            expect(page.locator("#connection-health")).to_contain_text("Coverage current")
            expect(page.locator("#connection-health")).to_contain_text("External notifications are disabled in demo mode.")
            expect(page.locator("#onboard-status")).to_contain_text("Synthetic mode")
            page.locator("#rows tr").filter(has_text="Payment without observed order").click()
            expect(page.locator("#detail")).to_contain_text("PAY-1042")
            page.get_by_role("button",name="Prepare reconciliation request").click()
            expect(page.locator("#detail")).to_contain_text("State: proposed")
            page.get_by_role("button",name="Approve exact plan").click()
            expect(page.locator("#detail")).to_contain_text("State: approved")
            page.get_by_role("button",name="Queue request").click()
            expect(page.locator("#detail")).to_contain_text("State: dispatched")
            page.get_by_role("button",name="Simulate order recovery").click()
            expect(page.locator("#resolved")).to_have_text("1")
            expect(page.locator("#detail")).to_contain_text("State: verified")
            page.select_option("#classification","late_delivery")
            page.locator("#classification-note").fill("Verified delayed delivery")
            page.get_by_role("button",name="Save alert review").click()
            expect(page.locator("#detail")).to_contain_text("Recorded: late_delivery")
            expect(page.locator("#quality-rows tr").filter(has_text="Payment without observed order")).to_contain_text("100.0%")
            page.select_option("#filter","resolved")
            expect(page.locator("#rows")).to_contain_text("Payment without observed order")
            page.select_option("#filter","all")
            page.get_by_role("button",name="Load settlement demo").click()
            expect(page.locator("#settlement-rows")).to_contain_text("PO-DEMO-1")
            expect(page.locator("#settlement-rows")).to_contain_text("Discrepancy")
            expect(page.locator("#rows")).to_contain_text("Bank deposit mismatch")
            page.locator("#settlement-rows tr").click()
            expect(page.locator("#settlement-detail")).to_contain_text("refunded 2,000")
            expect(page.locator("#settlement-detail")).to_contain_text("observed net fees 300")
            page.locator("#reserve-bps").fill("2000")
            page.get_by_role("button",name="Save planning estimate").click()
            expect(page.locator("#settlement-detail")).to_contain_text("Configured reserve: 20%")
            expect(page.locator("#settlement-detail")).to_contain_text("Estimated reserve: Unverified")
            page.get_by_role("button",name="Load additional scenarios").click()
            for title in ("Required order payment not observed","Refund without original payment","Refund amount or currency inconsistent","Processor payout overdue"):
                expect(page.locator("#rows")).to_contain_text(title)
            page.get_by_role("button",name="Load operations demo").click()
            for title in ("Paid subscription has no required service access","Physical count differs from book inventory","Vendor bill unit price differs from approved purchase order","Operation executed without prior required approval","Order total disagrees with recorded components","Approved vendor bill balance overdue","Changed supplier bank details used without required verification"):
                expect(page.locator("#rows")).to_contain_text(title)
            page.locator("#incident-search").fill("physical count")
            expect(page.locator("#rows tr")).to_have_count(1)
            page.locator("#rows tr").filter(has_text="Physical count differs from book inventory").click()
            expect(page.locator("#detail")).to_contain_text("physical_qty")
            page.set_viewport_size({"width":390,"height":844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),"Horizontal overflow"
            for kind,obj,value in [("order.created","ord",8000),("payment.succeeded","pi",8000),
                                   ("order.cancelled","ord",None),("payment.refunded","pi",5000)]:
                event=dict(id="caseB."+kind,kind=kind,ref="caseB",object_id=obj,
                           source="orders" if kind.startswith("order.") else "payments")
                if value is not None:
                    event.update(amount=value,currency="USD")
                engine.ingest(event)
            engine.scan()
            page.locator("#incident-search").fill("caseB")
            page.locator("#rows tr").filter(has_text="caseB").click(timeout=10000)
            expect(page.locator("#detail")).to_contain_text("Unrefunded balance $30.00")
            expect(page.locator("#detail")).to_contain_text("Cancellation evidence · HOLD")
            assert not errors,errors
            browser.close()
    finally:stop.set();server.shutdown();server.server_close();thread.join()
print("Rendered dashboard approval and recovery QA passed")
