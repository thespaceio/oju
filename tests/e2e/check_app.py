"""Drives the built site in a real browser: private contacts, near me, state view.

Usage: python tests/e2e/check_app.py http://localhost:8765/ [screenshot_dir]
Needs Playwright and Chrome. Not part of the unit test run.
"""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765/"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/oju-e2e")
OUT.mkdir(parents=True, exist_ok=True)
VCF = "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Tunde Bakare\r\nTEL:08031112222\r\nADR:;;;Ikeja;Lagos;;Nigeria\r\nEND:VCARD\r\nBEGIN:VCARD\r\nVERSION:3.0\r\nFN:Mama Kano\r\nTEL:08059990000\r\nADR:;;;;Kano;;\r\nEND:VCARD\r\nBEGIN:VCARD\r\nVERSION:3.0\r\nFN:Abroad Friend\r\nTEL:+447700900000\r\nEND:VCARD\r\n"


async def main():
    errors = []
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome")
        ctx = await b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                  device_scale_factor=2, geolocation={"latitude": 6.59, "longitude": 3.36},
                                  permissions=["geolocation"])
        pg = await ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        await pg.goto(URL)
        await pg.wait_for_timeout(2500)

        await pg.click("[data-tab=private]")
        await pg.fill("#vault-pass", "a long test passphrase")
        await pg.fill("#vault-pass2", "a long test passphrase")
        await pg.click("#panel-private button[type=submit]")
        await pg.wait_for_selector("text=Contacts (0)", timeout=15000)

        await pg.click("text=Add")
        await pg.fill("#c-name", "Ngozi Eze")
        await pg.fill("#c-phone", "0802 123 4567")
        await pg.fill("#c-area", "Lekki")
        await pg.check("#c-sos")
        await pg.click("#dialog button[type=submit]")
        await pg.wait_for_selector("text=Contacts (1)")

        await pg.set_input_files("#panel-private input[type=file][accept^='.vcf']",
                                 files=[{"name": "c.vcf", "mimeType": "text/vcard", "buffer": VCF.encode()}])
        await pg.wait_for_selector("text=Contacts (4)")
        await pg.click("#grip"); await pg.wait_for_timeout(300)
        await pg.screenshot(path=str(OUT / "contacts.png"))

        stored = await pg.evaluate("localStorage.getItem('oju.vault.v1')")
        assert stored and "Ngozi" not in stored and "Tunde" not in stored, "contacts must be stored encrypted"
        needs = await pg.locator("text=Needs an area to show on the map").count()
        assert needs == 1, f"expected the abroad contact to need an area, got {needs}"

        await pg.click("[data-tab=near]")
        await pg.click("text=Use my location")
        await pg.wait_for_selector("text=You are in Lagos", timeout=15000)
        await pg.wait_for_timeout(1200)
        near_text = await pg.inner_text("#panel-near")
        assert "Tunde Bakare" in near_text and "Ngozi Eze" in near_text, near_text[:400]
        assert near_text.index("Tunde Bakare") < near_text.index("Mama Kano") if "Mama Kano" in near_text else True
        assert "Ikeja Police Division" in near_text, "nearest police from OpenStreetMap"
        await pg.screenshot(path=str(OUT / "near.png"))

        # A rough network position (as browsers give without GPS) is flagged, and the area can be set by hand.
        await ctx.set_geolocation({"latitude": 7.38, "longitude": 3.95, "accuracy": 30000})
        await pg.click("text=Locate me again")
        await pg.wait_for_selector("text=only gave a rough position", timeout=20000)
        await pg.screenshot(path=str(OUT / "rough.png"))
        await pg.click("#panel-near >> text=Set my area")
        await pg.fill("#me-area", "Ikorodu")
        await pg.click("#dialog button[type=submit]")
        await pg.wait_for_selector("text=You are in Lagos", timeout=10000)
        await pg.wait_for_selector("text=Set by you: Ikorodu")
        await ctx.set_geolocation({"latitude": 6.59, "longitude": 3.36})

        # SOS lists the emergency contact with ready WhatsApp and SMS links carrying the location.
        await pg.click("#sos")
        await pg.wait_for_selector("text=Text all 1 emergency contact by SMS", timeout=15000)
        sms = await pg.get_attribute("text=Text all 1 emergency contact by SMS", "href")
        assert sms.startswith("sms:08021234567") and "maps.google.com" in sms, sms
        await pg.screenshot(path=str(OUT / "sos.png"))
        await pg.click("#dialog-close")

        await pg.click("[data-tab=private]")
        await pg.click("#panel-private >> text=Lock")
        await pg.wait_for_selector("text=Contacts are locked")
        await pg.fill("#vault-pass", "wrong passphrase")
        await pg.click("#panel-private button[type=submit]")
        await pg.wait_for_selector("text=Wrong passphrase")
        await pg.fill("#vault-pass", "a long test passphrase")
        await pg.click("#panel-private button[type=submit]")
        await pg.wait_for_selector("text=Contacts (4)")

        await pg.click("[data-tab=now]")
        await pg.click("#panel-now >> text=Zamfara")
        await pg.wait_for_selector("text=Zamfara State")
        await pg.screenshot(path=str(OUT / "state.png"))
        await b.close()
    if errors:
        raise SystemExit("page errors: " + "; ".join(errors))
    print("e2e ok, screenshots in", OUT)


asyncio.run(main())
