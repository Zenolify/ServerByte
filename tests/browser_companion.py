"""Exercise the companion with a disposable dashboard and simulated readouts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    config = Path(tmp) / 'home.json'
    config.write_text(json.dumps({'services': {}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))}
    env.update(SERVERBYTE_CONFIG=str(config), SERVERBYTE_DATA_DIR=tmp)
    server = subprocess.Popen([sys.executable, 'server.py', '--port', '0'], env=env,
                              stdout=subprocess.PIPE, text=True)
    try:
        address = server.stdout.readline().strip().split()[-1]
        browser = pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        vitals = {'cpuPercent': 96, 'memoryPercent': 30, 'diskPercent': 25, 'hostFresh': True}
        resting = True

        def readouts(route):
            response = route.fetch()
            data = response.json()
            data['vitals'].update(vitals)
            data['recovery']['resting'] = resting
            data['alerts'] = []
            route.fulfill(response=response, json=data)

        page.context.route('**/api/state?view=pet', readouts)
        page.goto(address+'/#pet')
        expect(page.locator('#mood')).to_contain_text('Cooling down')
        page.select_option('#theme', 'orbit')
        expect(page.locator('#greeting')).to_contain_text('lunar outpost')
        vitals['cpuPercent'] = 20
        resting = False
        expect(page.locator('#mood')).to_have_text('Recovered · All clear', timeout=10000)
        page.click('#weather')
        page.select_option('#companion-motion', 'low')
        page.evaluate("""() => {
            window.paints=0;
            const ctx=document.querySelector('#scene').getContext('2d');
            const draw=ctx.drawImage.bind(ctx);
            ctx.drawImage=(...args)=>{window.paints++;return draw(...args)};
        }""")
        page.wait_for_timeout(750)
        assert page.evaluate('window.paints') == 0
        page.select_option('#companion-motion', 'auto')
        # Poll from the test process. Page-side expression polling needs unsafe-eval.
        for _ in range(30):
            if page.evaluate('window.paints') >= 2:
                break
            page.wait_for_timeout(100)
        assert page.evaluate('window.paints') >= 2
        # The preference change paints one static frame. Measure recurring work afterwards.
        page.evaluate("""() => {
            const reduce=matchMedia('(prefers-reduced-motion: reduce)')
            window.reducedApplied=new Promise(resolve=>{
                reduce.addEventListener('change',()=>requestAnimationFrame(()=>resolve(true)),{once:true})
                setTimeout(()=>resolve(false),3000)
            })
        }""")
        page.emulate_media(reduced_motion='reduce')
        assert page.evaluate('window.reducedApplied')
        page.evaluate('window.paints=0')
        page.wait_for_timeout(750)
        assert page.evaluate('window.paints') == 0

        page.evaluate("Object.defineProperty(window, 'documentPictureInPicture', {value: undefined})")
        with page.expect_popup() as window:
            page.click('#float-companion')
        popup = window.value
        expect(popup.locator('h1')).to_have_text('Frost')
        expect(popup.locator('.floating-vitals')).to_contain_text('CPU 20%')
        assert popup.evaluate('window.opener') is None
        assert not errors, errors
        browser.close()
    finally:
        server.terminate()
        server.wait(5)
