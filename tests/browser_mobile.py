"""PWA smoke on ephemeral loopback, with no real push provider or home data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright


with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
    config = Path(temp) / 'home.json'
    config.write_text('{"services":{}}')
    env = {k: v for k,v in os.environ.items() if not k.startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))}
    env.update(SERVERBYTE_CONFIG=str(config), SERVERBYTE_DATA_DIR=temp)
    server = subprocess.Popen([sys.executable, 'server.py', '--port', '0'], env=env,
                              stdout=subprocess.PIPE, text=True)
    try:
        url = server.stdout.readline().strip().split()[-1]
        assert url.startswith('http://127.0.0.1:')
        browser = pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        context = browser.new_context(viewport={'width': 375, 'height': 812}, has_touch=True)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_selector('body[data-access=admin]')
        for _ in range(60):
            if page.evaluate('!!navigator.serviceWorker.controller'):
                break
            page.wait_for_timeout(100)
        assert page.evaluate('!!navigator.serviceWorker.controller')
        assert page.evaluate('caches.keys()') == []
        page.evaluate('''() => {
          const main = document.querySelector('main')
          const point = x => new Touch({identifier: 1, target: main, clientX: x, clientY: 125})
          main.dispatchEvent(new TouchEvent('touchstart', {touches:[point(280)]}))
          main.dispatchEvent(new TouchEvent('touchend', {changedTouches:[point(90)]}))
        }''')
        expect(page.locator('#monitor')).to_be_visible()
        for width in (320,375,414,768):
            page.set_viewport_size({'width':width,'height':812})
            for view in ('dashboard','pet','monitor','diagnostics'):
                page.click(f'header nav a[href="#{view}"]')
                expect(page.locator('#'+view)).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (view,width)
        page.click('header nav a[href="#dashboard"]')
        page.set_viewport_size({'width': 320, 'height': 700})
        page.click('#layout')
        expect(page.locator('#layout-by-screen')).not_to_be_checked()
        page.check('#layout-by-screen')
        page.fill('#layout-name', 'Compact phone dashboard')
        page.select_option('#layout-preset', 'compact')
        page.click('#create-layout')
        assert page.locator('#layout-panel').evaluate('el => el.scrollWidth <= el.clientWidth')
        page.locator('#layout-panel').get_by_role('button', name='Done').click()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        grid = page.locator('#dashboard-widgets')
        expect(grid).to_have_attribute('data-preset', 'compact')
        page.set_viewport_size({'width': 701, 'height': 800})
        expect(grid).to_have_attribute('data-preset', 'normal')
        page.reload()
        page.wait_for_selector('body[data-access=admin]')
        expect(grid).to_have_attribute('data-preset', 'normal')
        page.set_viewport_size({'width': 375, 'height': 800})
        expect(grid).to_have_attribute('data-preset', 'compact')
        page.click('#notifications')
        context.set_offline(True)
        expect(page.locator('#privacy')).to_be_visible()
        expect(page.locator('#dashboard')).to_be_hidden()
        expect(page.locator('#notification-panel')).to_be_hidden()
        page.reload()
        expect(page.get_by_role('heading', name='Disconnected')).to_be_visible()
        assert page.locator('#dashboard').count() == 0
        assert page.evaluate('caches.keys()') == []
        context.set_offline(False)
        page.get_by_text('Try again').click()
        page.wait_for_selector('body[data-access=admin]')
        assert not errors, errors
        browser.close()
    finally:
        server.terminate()
        server.wait(5)
