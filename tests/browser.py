"""End-to-end smoke test, using a disposable database and no configured services."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright, expect


def stale_host(route):
    response = route.fetch()
    data = response.json()
    data['vitals'].update(hostFresh=False, cpuPercent=None, memoryPercent=None, diskPercent=None,
                          memoryTotal=None, diskFree=None, uptimeSeconds=None)
    data['alerts'] = data['unconfirmedAlerts'] = ['D: drive failure predicted']
    route.fulfill(response=response, json=data)


def monitor_fixture(route, second_drive, dashboard=False):
    response = route.fetch()
    data = response.json()
    data.update(system='Windows', drives={
        'C:': dict(free=128_000_000_000, total=256_000_000_000, disk=0,
                   readBps=1_500_000, writeBps=0, temperatureC=35, failurePredicted=True),
        'D:': second_drive,
    }, services={
        'Backup <img src=x>': dict(ok=False, detail='Heartbeat stale', activity={'ageSeconds': 3660},
                                   incident={'outageSeconds': 150, 'lastOutageSeconds': 30}),
        'Media library': dict(ok=None, detail='Scheduled maintenance', maintenance=True,
                              maintenanceWindow='03:00-03:30', activity={}, incident={'outageSeconds': 45}),
        'Game': dict(ok=True, kind='minecraft', detail='Java status', ms=7, incident={},
                     activity=dict(version='1.21.4', playersOnline=0, playersMax=20)),
        'Game proxy': dict(ok=True, detail='Java status', ms=2, incident={}, activity={}),
        'Photos': dict(ok=False, detail='Kopia snapshot stale', incident={},
                       activity=dict(lastBackup=1700000000, backupAgeSeconds=90000)),
        'Peer': dict(ok=False, detail='Syncthing incomplete', incident={}, activity=dict(syncPercent=99.999)),
        'Web service': dict(ok=True, kind='http', detail='HTTP 200', ms=5, activity={}, incident={},
                            launchUrl='http://127.0.0.1:8080/'),
    })
    if dashboard:
        data['settings'].update(serverName='Rack <img src=x>', location='Office', hardware='Fixture SFF',
                                chassis='sff', cpu=80, ram=80, disk=80)
        data['vitals'].update(hostFresh=True, cpuPercent=90, memoryPercent=30, diskPercent=35)
        data.update(lastCheck=int(time.time()), persisted=True, alerts=['CPU limit reached'], peers={
            'Backup rack <img src=x>': dict(cpu=11, ram=22, disk=33, services=2),
            'Offline rack': None,
        })
        data['services']['Game']['uptimeHistory'] = dict(
            start=int(time.time()) - 86400, buckets=[None, [1, 1], [0, 1], [1, 2]] + [None] * 20)
        data['services']['Game']['launchUrl'] = 'javascript:alert(1)'
    route.fulfill(response=response, json=data)


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    config = Path(tmp) / 'home.json'
    config.write_text(json.dumps({'services': {}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))}
    env.update(SERVERBYTE_CONFIG=str(config), SERVERBYTE_DATA_DIR=tmp)
    server = subprocess.Popen([sys.executable, 'server.py', '--port', '0'], env=env,
                              stdout=subprocess.PIPE, text=True)
    try:
        url = server.stdout.readline().strip().split()[-1]
        assert url.startswith('http://127.0.0.1:')
        browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH'))
        page = browser.new_page(viewport={'width': 1440, 'height': 960})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('console', lambda msg: print(msg.text) if msg.type == 'error' else None)
        page.goto(url)
        expect(page.locator('.brand')).to_have_text('ServerByte')
        expect(page.locator('#dashboard')).to_be_visible()
        expect(page.locator('header nav a[href="#dashboard"]')).to_have_attribute('aria-current', 'page')
        expect(page.locator('#server-name')).to_have_text('Home server')
        page.click('#sidebar-toggle')
        expect(page.locator('#sidebar-toggle')).to_have_attribute('aria-expanded', 'false')
        page.click('#sidebar-toggle')
        page.keyboard.press('Control+k')
        page.fill('#command-query', 'monitor')
        expect(page.locator('#command-results a')).to_have_count(1)
        page.keyboard.press('Escape')
        page.click('#portal-settings')
        page.select_option('#portal-theme', 'oled')
        expect(page.locator('body')).to_have_attribute('data-portal-theme', 'oled')
        page.click('#manage-bookmarks')
        page.fill('#add-bookmark [name=name]', 'Personal docs')
        page.fill('#add-bookmark [name=url]', 'https://example.com/docs')
        page.click('#add-bookmark button')
        page.locator('#bookmarks-panel').get_by_role('button', name='Done').click()
        page.reload()
        expect(page.locator('body')).to_have_attribute('data-portal-theme', 'oled')
        expect(page.locator('#bookmark-links a')).to_have_attribute('href', 'https://example.com/docs')
        page.click('#service-launcher')
        expect(page.locator('#launcher-panel')).to_be_visible()
        page.keyboard.press('Escape')
        page.click('#insights3 summary')
        expect(page.locator('#summary3')).to_contain_text('Daily health report')
        page.select_option('#insights3 select','7')
        expect(page.locator('#summary3')).to_contain_text('Weekly health report')
        page.click('#insights3 summary')
        page.click('#remote-access summary')
        page.select_option('#remote-access select[name=mode]', 'caddy')
        page.fill('#remote-access input[name=hostname]', 'status.example.org')
        page.click('#remote-access button[type=submit]')
        expect(page.locator('.remote-access-output')).to_contain_text('status.example.org')
        # Render a mocked verification reply without connecting to any external host.
        page.route('**/api/remote-access', lambda route: route.fulfill(json={
            'tls': True, 'reachable': True, 'denied': True, 'status': 401,
            'mobileQr': [[True, False], [False, True]],
        }))
        page.get_by_role('button', name='Verify configured HTTPS').click()
        expect(page.locator('.remote-access-qr')).to_be_visible()
        page.fill('#remote-access input[name=hostname]', 'changed.example.org')
        expect(page.locator('.remote-access-qr')).to_have_count(0)
        page.unroute('**/api/remote-access')
        page.click('#remote-access summary')
        page.click("#admin-tools summary")
        expect(page.locator("#admin-tools")).to_contain_text("Back up saved settings")
        page.click("#admin-tools summary")
        expect(page.locator('#pet')).to_be_hidden()
        page.click('#layout')
        page.get_by_role('button', name='Hide Services').click()
        page.get_by_role('button', name='Narrow Resources').click()
        page.get_by_role('button', name='Move up Resources').click()
        page.get_by_role('button', name='Done').click()
        page.reload()
        expect(page.locator('[data-widget]').first).to_have_attribute('data-widget', 'resources')
        expect(page.locator('[data-widget="resources"]')).to_have_attribute('data-wide', 'false')
        expect(page.locator('[data-widget="services"]')).to_be_hidden()
        page.click('#layout')
        page.fill('#layout-name', 'Phone <img src=x>')
        page.select_option('#layout-preset', 'compact')
        page.click('#create-layout')
        expect(page.locator('#layout-panel img')).to_have_count(0)
        expect(page.locator('[data-widget]').first).to_have_attribute('data-widget', 'services')
        page.get_by_role('button', name='Hide Resources').click()
        page.reload()
        expect(page.locator('[data-widget="services"]')).to_be_visible()
        expect(page.locator('[data-widget="resources"]')).to_be_hidden()
        page.click('#layout')
        page.select_option('#layout-select', 'default')
        expect(page.locator('[data-widget="services"]')).to_be_hidden()
        expect(page.locator('[data-widget="resources"]')).to_be_visible()
        page.select_option('#layout-select', label='Phone <img src=x>')
        expect(page.locator('[data-widget="resources"]')).to_be_hidden()
        page.click('#delete-layout')
        expect(page.locator('#layout-select')).to_have_value('default')
        expect(page.locator('#delete-layout')).to_be_disabled()
        page.click('#reset-layout')
        page.get_by_role('button', name='Done').click()
        expect(page.locator('[data-widget="services"]')).to_be_visible()
        def dashboard_data(route):
            monitor_fixture(route, {}, dashboard=True)
        page.route('**/api/state?view=dashboard', dashboard_data)
        page.reload()
        expect(page.locator('#server-name')).to_have_text('Rack <img src=x>')
        expect(page.locator('#server-name img')).to_have_count(0)
        page.emulate_media(reduced_motion='reduce')
        page.click('#tv-open')
        expect(page.locator('#tv-cycle')).to_have_attribute('aria-pressed', 'false')
        expect(page.locator('#tv-cards')).to_contain_text('90%')
        page.click('#tv-next')
        expect(page.locator('#tv-cards')).to_contain_text('Backup <img src=x>')
        expect(page.locator('#tv img')).to_have_count(0)
        page.click('#tv-cycle')
        expect(page.locator('#tv-cycle')).to_have_attribute('aria-pressed', 'true')
        page.click('#tv-exit')
        expect(page.locator('#tv')).to_be_hidden()
        page.emulate_media(reduced_motion='no-preference')
        expect(page.locator('#server-description')).to_have_text('Office · Fixture SFF')
        expect(page.locator('#server-sff')).to_be_visible()
        expect(page.locator('#server-tower')).to_be_hidden()
        expect(page.locator('#health-score')).to_have_text('75/100')
        expect(page.locator('#health-message')).to_contain_text('3 failed out of 6 completed checks')
        page.click('#layout')
        layout = page.locator('#layout-panel')
        layout.get_by_role('button', name='Add Multi-server overview').click()
        layout.get_by_role('button', name='Add Personal note').click()
        layout.locator('[data-control="peers"] .widget-grip').drag_to(
            layout.locator('[data-control="overview"]'), target_position={'x': 25, 'y': 5})
        expect(layout.locator('[data-control]').first).to_have_attribute('data-control', 'peers')
        page.select_option('#dashboard-theme', 'midnight')
        layout.get_by_text('Edit personal note').click()
        page.fill('#edit-dashboard-note', 'Replace filter <img src=x>')
        layout.get_by_text('Service icons').click()
        page.select_option('#dashboard-icon-service', 'Web service')
        page.select_option('#dashboard-icon', 'server')
        layout.get_by_role('button', name='Done').click()
        page.reload()
        expect(page.locator('body')).to_have_attribute('data-dashboard-theme', 'midnight')
        expect(page.locator('[data-widget]').first).to_have_attribute('data-widget', 'peers')
        expect(page.locator('#dashboard-peers')).to_contain_text('Backup rack <img src=x>')
        expect(page.locator('#dashboard-peers')).to_contain_text('22%')
        expect(page.locator('.peer-card').filter(has_text='Offline rack')).to_contain_text('Unavailable')
        expect(page.locator('#dashboard-peers img')).to_have_count(0)
        expect(page.locator('#dashboard-note')).to_have_text('Replace filter <img src=x>')
        expect(page.locator('#dashboard-note img')).to_have_count(0)
        expect(page.locator('.service-card').filter(has_text='Web service').locator('.service-icon')).to_have_attribute('data-icon', 'server')
        game = page.locator('.service-card').filter(has=page.get_by_role('heading', name='Game', exact=True))
        expect(game).to_contain_text('0/20 players')
        checks = game.locator('.service-uptime')
        expect(checks).to_be_visible()
        expect(checks).to_contain_text('2 of 4 checks passed')
        bars = checks.locator('.uptime-buckets > .uptime-bucket')
        expect(bars).to_have_count(24)
        for index, status in enumerate(('gap', 'pass', 'fail', 'mixed')):
            expect(bars.nth(index)).to_have_attribute('data-status', status)
        expect(page.locator('.service-uptime')).to_have_count(1)
        drilldown = game.locator('details.service-drilldown')
        drilldown.locator('summary').click()
        expect(drilldown.locator('.uptime-history-list li')).to_have_count(24)
        expect(drilldown.locator('.uptime-legend')).to_be_visible()
        expect(drilldown.locator('dt').first).to_contain_text('Player slots available')
        expect(drilldown.locator('dd').first).to_contain_text('20')
        expect(game.get_by_role('link')).to_have_count(0)
        launch = page.locator('#dashboard-services').get_by_role('link', name='Open service')
        expect(launch).to_have_attribute('href', 'http://127.0.0.1:8080/')
        expect(launch).to_have_attribute('rel', 'noopener noreferrer')
        expect(game.locator('[data-pin]')).to_have_count(0)
        page.locator('#dashboard-services [data-pin]').click()
        expect(game.locator('.service-drilldown[open]')).to_be_visible()
        drilldown.locator('summary').click()
        shortcut = page.locator('#quick-links a')
        expect(shortcut).to_have_text('Web service ↗')
        expect(shortcut.locator('.service-icon')).to_have_attribute('data-icon', 'server')
        expect(shortcut).to_have_attribute('href', 'http://127.0.0.1:8080/')
        page.reload()
        expect(shortcut).to_be_visible()
        page.locator('#quick-links [data-pin]').click()
        expect(page.locator('#quick-access')).to_be_hidden()
        page.click('#notifications')
        expect(page.locator('#notification-panel')).to_be_visible()
        expect(page.locator('#notification-list')).to_contain_text('CPU limit reached')
        expect(page.locator('#notification-list')).to_contain_text('Backup <img src=x> check failed')
        expect(page.locator('#notification-list img')).to_have_count(0)
        page.locator('#notification-panel').get_by_role('button', name='Close').click()
        page.unroute('**/api/state?view=dashboard', dashboard_data)
        page.click('header nav a[href="#pet"]')
        expect(page.locator('#greeting')).to_contain_text('Frost')
        page.click('#settings')
        expect(page.locator('#preferences')).to_be_visible()
        page.click('#cancel')
        page.goto(url + '/#settings')
        expect(page.locator('#preferences')).to_be_visible()
        page.click('#cancel')
        page.click('header nav a[href="#pet"]')
        for theme in ('spring', 'summer', 'autumn', 'city', 'orbit', 'cavern', 'winter'):
            page.select_option('#theme', theme)
            expect(page.locator('body')).to_have_attribute('data-theme', theme)
            page.wait_for_timeout(160)
            assert page.evaluate("""() => {
                const a=document.querySelector('canvas').getContext('2d').getImageData(0,0,400,148)
                return new Set(new Uint32Array(a.data.buffer)).size>50
            }""")
        # Count actual canvas copies with the low-resource setting.
        page.emulate_media(reduced_motion='no-preference')
        expect(page.locator('#weather')).to_have_attribute('aria-pressed', 'false')
        page.select_option('#companion-motion', 'low')
        page.evaluate("""() => {
            window.blits=0
            const ctx=document.querySelector('canvas').getContext('2d')
            const paint=ctx.drawImage.bind(ctx)
            ctx.drawImage=(...args)=>{window.blits++;return paint(...args)}
        }""")
        page.wait_for_timeout(850)
        assert page.evaluate('window.blits') == 0
        page.click('#weather')
        page.select_option('#companion-motion', 'auto')
        for _ in range(30):
            if page.evaluate('window.blits') >= 3:
                break
            page.wait_for_timeout(100)
        assert page.evaluate('window.blits') >= 3
        print('Static mode: 0 recurring canvas copies. Optional motion resumed.')
        # Pause polling and rendering together. Simulate a hidden document deterministically.
        page.evaluate("""() => {
            window.hiddenForTest=true
            Object.defineProperty(document,'hidden',{configurable:true,get:()=>window.hiddenForTest})
            document.dispatchEvent(new Event('visibilitychange'))
            window.pausedRequests=0
            window.pausedPaints=0
            const fetch0=window.fetch
            window.fetch=(...args)=>{if(window.hiddenForTest)window.pausedRequests++;return fetch0(...args)}
            const ctx=document.querySelector('canvas').getContext('2d')
            const paint=ctx.drawImage.bind(ctx)
            ctx.drawImage=(...args)=>{if(window.hiddenForTest)window.pausedPaints++;return paint(...args)}
        }""")
        page.wait_for_timeout(5250)
        assert page.evaluate('() => [window.pausedRequests,window.pausedPaints]') == [0, 0]
        with page.expect_response(lambda r: '/api/state?view=pet' in r.url):
            page.evaluate("""() => {
                window.hiddenForTest=false
                delete document.hidden
                document.dispatchEvent(new Event('visibilitychange'))
            }""")
        page.click('#weather')
        expect(page.locator('#weather')).to_have_attribute('aria-pressed', 'false')
        page.click('#poke')
        expect(page.locator('#pokes')).to_contain_text('1 pet')
        page.click('#edit')
        page.fill('[name=serverName]', 'Home lab')
        page.fill('[name=location]', 'Study')
        page.select_option('[name=chassis]', 'tower')
        page.fill('#prefs [name=name]', 'Nimbus')
        page.fill('[name=watts]', '25')
        page.fill('[name=tariff]', '30')
        page.click('#prefs .primary')
        expect(page.locator('#greeting')).to_contain_text('Nimbus')
        page.reload()
        expect(page.locator('#greeting')).to_contain_text('Nimbus')
        second_drive = dict(free=None, total=None, disk=None, readBps=None, writeBps=None)
        page.route('**/api/state?view=monitor', lambda route: monitor_fixture(route, second_drive))
        for width in (1440, 375):
            page.set_viewport_size({'width': width, 'height': 840})
            for view in ('dashboard', 'pet', 'monitor', 'diagnostics'):
                page.click(f'header nav a[href="#{view}"]')
                expect(page.locator('#' + view)).to_be_visible()
                if view == 'dashboard':
                    expect(page.locator('#server-name')).to_have_text('Home lab')
                    expect(page.locator('#server-description')).to_contain_text('Study')
                    expect(page.locator('#server-tower')).to_be_visible()
                if view == 'monitor':
                    page.click('#monitor-jumps a[href="#monitor/map"]')
                    expect(page.locator('#map-panel')).to_have_attribute('open','')
                    expect(page.locator('.map-path')).to_contain_text('Backup <img src=x>')
                    page.locator('.map-list button').filter(has_text='Photos').click()
                    expect(page.locator('.map-path')).to_contain_text('Photos')
                    expect(page.locator('#topology img')).to_have_count(0)
                    page.click('#monitor-jumps a[href="#monitor/incidents"]')
                    expect(page.locator('#incident-search')).to_be_in_viewport()
                    page.fill('#incident-search', 'unmatched synthetic phrase')
                    expect(page.locator('#incident-list > li')).to_have_count(0)
                    expect(page.locator('#charts svg')).to_have_count(4)
                    expect(page.locator('#signals summary').first).to_contain_text('Resources')
                    page.click('#health-report [data-period="7"]')
                    expect(page.locator('#report-content')).to_contain_text('Service availability')
                    with page.expect_download() as export:
                        page.click('#report-csv')
                    assert export.value.suggested_filename == 'serverbyte-7d.csv'
                    assert 'Unknown (s)' in export.value.path().read_text()
                    expect(page.locator('#cost')).to_contain_text('£1.26')
                    expect(page.locator('#usage-report')).to_be_visible()
                    primary = page.locator('#drives .row').filter(has_text='C:')
                    expect(primary).to_contain_text('128.0 GB free of 256.0 GB')
                    expect(primary).to_contain_text('50% used')
                    expect(primary).to_contain_text('Physical disk 0 · Read 1.5 MB/s · Write 0 B/s')
                    expect(primary).to_contain_text('35 °C · Failure predicted')
                    secondary = page.locator('#drives .row').filter(has_text='D:')
                    if width == 1440:
                        expect(secondary).to_contain_text('Fixed volume unavailable')
                    else:
                        expect(secondary).to_contain_text('Physical disk 1 · Physical disk I/O unavailable')
                        expect(secondary).to_contain_text('Temperature unavailable · Failure prediction unavailable')
                    heartbeat = page.locator('#checks .row').filter(has_text='Backup <img src=x>')
                    expect(heartbeat).to_contain_text('Heartbeat age 1h 1m')
                    expect(heartbeat).to_contain_text('Observed outage 2m 30s · Last observed outage 0m 30s')
                    expect(heartbeat.locator('img')).to_have_count(0)
                    maintenance = page.locator('#checks .row').filter(has_text='Media library')
                    expect(maintenance).to_contain_text('Observed outage before pause 0m 45s')
                    expect(maintenance).to_contain_text('Daily maintenance 03:00-03:30 server time')
                    expect(maintenance.locator('.tag')).to_have_text('Maintenance')
                    expect(page.locator('#checks').get_by_text('HTTP 200 · 5 ms')).to_be_visible()
                    expect(page.locator('#checks')).to_contain_text('Java status · Version 1.21.4 · 0/20 players · 7 ms')
                    expect(page.locator('#checks')).to_contain_text('Version unavailable · Player count unavailable')
                    expect(page.locator('#checks')).to_contain_text('Last successful snapshot')
                    expect(page.locator('#checks')).to_contain_text('Restore unverified')
                    expect(page.locator('#checks')).to_contain_text('Syncthing incomplete · Peer <100%')
                    for period in ('5m', '15m', '1h'):
                        page.click(f'[data-days="{period}"]')
                        expect(page.locator(f'#charts svg[aria-label$="over {period}"]')).to_have_count(4)
                        expect(page.locator('#trend')).to_contain_text('Previous equal period')
                    page.click('[data-days="live"]')
                    expect(page.locator('#charts svg[aria-label*="last minute"]')).to_have_count(4)
                    expect(page.locator('#live-range')).to_be_visible()
                    expect(page.locator('#history-availability')).to_be_hidden()
                    expect(page.locator('#charts circle').first).to_be_visible(timeout=6500)
                    page.click('[data-days="30"]')
                    expect(page.locator('#history-availability')).to_be_visible()
                    expect(page.locator('#charts svg[aria-label*="30 days"]')).to_have_count(4)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width, view)
            second_drive.update(free=250_000_000_000, total=1_000_000_000_000, disk=1,
                                temperatureC=None, failurePredicted=None)
        page.goto(url + '/developer/')
        expect(page).to_have_url(url + '/#diagnostics')
        page.get_by_role('link', name='Validate configuration').click()
        expect(page.locator('#configuration-result')).to_contain_text('Saved configuration is valid')
        config.write_text('{ invalid')
        page.click('#validate-configuration')
        expect(page.locator('#configuration-result')).to_contain_text('Invalid JSON at line 1')
        config.write_text(json.dumps({'services': {}}))
        for tab in ('services', 'incidents', 'logs', 'recovery'):
            page.click(f'[data-diagnostics-tab="{tab}"]')
            expect(page.locator(f'#diagnostics-{tab}')).to_be_visible()
        expect(page.locator('#local-ai')).to_be_hidden()
        page.locator('#advanced-diagnostics summary').click()
        page.click('#demo')
        expect(page.locator('#worker')).to_contain_text('paused', timeout=7000)
        expect(page.locator('#worker')).to_contain_text('finished', timeout=16000)
        expect(page.locator('#queue .row')).to_have_count(3)
        page.click('[data-diagnostics-tab="logs"]')
        page.select_option('#filter', 'worker')
        page.fill('#event-search', 'reports finished')
        expect(page.locator('#events .row')).to_have_count(1)
        expect(page.locator('#events')).to_contain_text('All three reports finished')
        page.select_option('#filter', 'home')
        expect(page.locator('#events')).to_contain_text('No matching events')
        assert page.request.post(url + '/api/demo').status == 403
        assert page.request.get(url + '/api/report').status == 200
        assert not errors, errors
        page.close()
        private = Path(tmp) / 'private'
        private.mkdir()
        config = private / 'home.json'
        config.write_text(json.dumps({'services': {}, 'privateAccess': True}))
        password = secrets.token_urlsafe(32)
        env.update(SERVERBYTE_CONFIG=str(config), SERVERBYTE_DATA_DIR=str(private),
                   SERVERBYTE_VIEW_PASSWORD=password)
        protected = subprocess.Popen([sys.executable, 'server.py', '--port', '0'], env=env,
                                     stdout=subprocess.PIPE, text=True)
        try:
            url = protected.stdout.readline().strip().split()[-1]
            assert url.startswith('http://127.0.0.1:')
            page = browser.new_page(viewport={'width': 375, 'height': 840},
                                    http_credentials={'username': 'viewer', 'password': password})
            requests = []
            page.on('request', lambda req: requests.append((req.method, req.url)))
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.goto(url + '/#developer')
            expect(page.locator('#viewer')).to_be_visible()
            page.evaluate("""() => localStorage.setItem('serverbyte.dashboard.layout',
                JSON.stringify([{id:'peers', visible:true, wide:true}]))""")
            page.reload()
            expect(page.locator('#viewer')).to_be_visible()
            expect(page.locator('[data-widget="peers"]')).to_be_hidden()
            page.click('#layout')
            expect(page.locator('[data-control="peers"]')).to_have_count(0)
            page.locator('#layout-panel').get_by_role('button', name='Done').click()
            expect(page.locator('#dashboard')).to_be_visible()
            expect(page.locator('#server-name')).to_have_text('Home server')
            page.route('**/api/state?view=dashboard', dashboard_data)
            page.reload()
            expect(page.locator('#server-name')).to_have_text('Rack <img src=x>')
            expect(page.locator('#server-description')).to_be_hidden()
            expect(page.locator('#dashboard-services').get_by_role('link')).to_have_count(0)
            expect(page.locator('.service-uptime')).to_have_count(0)
            expect(page.locator('.service-drilldown')).to_have_count(0)
            page.unroute('**/api/state?view=dashboard', dashboard_data)
            page.click('header nav a[href="#pet"]')
            expect(page.locator('#greeting')).to_contain_text('Frost')
            for selector in ('#settings', '#poke', '#edit', '#theme', '#diagnostics', 'header nav a[href="#diagnostics"]'):
                expect(page.locator(selector)).to_be_hidden()
            page.click('header nav a[href="#monitor"]')
            expect(page.locator('#charts svg')).to_have_count(4)
            expect(page.locator('#quick-access')).to_be_hidden()
            expect(page.locator('#dashboard-services [data-pin]')).to_have_count(0)
            expect(page.locator('#checks')).to_contain_text('No checks configured')
            for selector in ('#containers', '#peers', '#cost'):
                expect(page.locator(selector)).to_be_hidden()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.route('**/api/state?view=pet', stale_host)
            page.click('header nav a[href="#pet"]')
            expect(page.locator('#warning')).to_contain_text('Host readings unavailable or stale')
            expect(page.locator('#warning')).to_contain_text('D: drive failure predicted (awaiting reading)')
            expect(page.locator('#eyebrow')).to_contain_text('UPTIME UNKNOWN')
            expect(page.locator('#mood')).to_have_text('Waiting for host readings')
            expect(page.locator('#cards .metric').first).to_have_text('—')
            page.unroute('**/api/state?view=pet', stale_host)
            page.reload()
            expect(page.locator('#live')).to_contain_text('Connected')
            expect(page.locator('#warning')).to_be_hidden()
            for route in ('diagnostics', 'event-history', 'config-validation'):
                assert page.request.get(url + '/api/' + route).status == 403
            assert all(method == 'GET' and not any('/api/' + route in path for route in
                       ('diagnostics', 'event-history', 'config-validation')) for method, path in requests)
            assert not errors, errors
            print('Authenticated mobile viewer passed.')
        finally:
            protected.terminate()
            protected.wait(timeout=10)
        config.write_text(json.dumps({'services': {}, 'privateAccess': True, 'browserLogin': True, 'browserAccounts': True}))
        env['SERVERBYTE_ADMIN_PASSWORD'] = secrets.token_urlsafe(32)
        login = subprocess.Popen([sys.executable, 'server.py', '--port', '0'], env=env,
                                 stdout=subprocess.PIPE, text=True)
        try:
            url = login.stdout.readline().strip().split()[-1]
            assert url.startswith('http://127.0.0.1:')
            page = browser.new_page(viewport={'width': 375, 'height': 840})
            page.goto(url + '/#monitor')
            page.fill('#username', 'viewer')
            page.fill('#password', 'wrong')
            page.click('#submit')
            expect(page.locator('#message')).to_contain_text('incorrect')
            page.fill('#password', password)
            page.click('#submit')
            expect(page.locator('#viewer')).to_be_visible()
            expect(page.locator('#monitor')).to_be_visible()
            expect(page.locator('#settings')).to_be_hidden()
            page.click('#logout')
            expect(page.locator('#login')).to_be_visible()
            assert page.request.get(url + '/api/state').status == 401
            page.goto(url + '/login.html')
            page.fill('#username', 'admin')
            page.fill('#password', env['SERVERBYTE_ADMIN_PASSWORD'])
            page.click('#submit')
            page.click('header nav a[href="#monitor"]')
            page.click('#monitor-jumps a[href="#monitor/incidents"]')
            first = page.locator('#incident-list [data-incident-id]').first
            first.locator('[data-incident-action=acknowledge]').click()
            expect(page.locator('#incident-feedback')).to_have_text('Event acknowledged.')
            first.locator('summary').click()
            first.locator('textarea').fill('Checked <img src=x>')
            first.locator('[data-incident-action=save-note]').click()
            expect(page.locator('#incident-feedback')).to_have_text('Note saved.')
            expect(first.locator('.incident-saved-note')).to_have_text('Checked <img src=x>')
            expect(first.locator('img')).to_have_count(0)
            page.click('header nav a[href="#dashboard"]')
            page.click('#management summary')
            for section, panel in [('services','services'), ('docker','docker'), ('domains','domains'),
                                   ('security','access'), ('maintenance','maintenance')]:
                page.click(f'#management [data-category="{section}"]')
                expect(page.locator('#manage-' + panel)).to_be_visible()
            for minutes, text in [('15','Paused for'), ('0','Alerts enabled')]:
                page.select_option('#manage-maintenance select', minutes)
                page.once('dialog', lambda dialog: dialog.accept())
                page.locator('#manage-maintenance button', has_text='Apply pause').click()
                expect(page.locator('#manage-maintenance strong')).to_contain_text(text)
            page.click('#management summary')
            page.click('#portal-settings')
            page.click('[data-open-admin=accounts]')
            named_password = secrets.token_urlsafe(32)
            page.fill('#accounts3 [name=username]', 'layoutadmin')
            page.select_option('#accounts3 [name=role]', 'admin')
            page.fill('#accounts3 [name=password]', named_password)
            page.click('#accounts3 button[type=submit]')
            expect(page.locator('#accounts3 li').filter(has_text='layoutadmin')).to_be_visible()
            for width in (375, 1000):
                device = browser.new_page(viewport={'width': width, 'height': 810})
                device.goto(url + '/#dashboard')
                device.fill('#username', 'layoutadmin')
                device.fill('#password', named_password)
                device.click('#submit')
                device.click('#layout')
                if width == 375:
                    device.fill('#layout-name', 'Evening')
                    device.select_option('#layout-preset', 'compact')
                    device.click('#create-layout')
                    device.click('#save-account-layout')
                    expect(device.locator('#layout-sync-status')).to_contain_text('saved to your account')
                else:
                    device.on('dialog', lambda dialog: dialog.accept())
                    device.click('#load-account-layout')
                    expect(device.locator('#layout-select')).to_have_value('evening')
                    expect(device.locator('#dashboard-widgets')).to_have_attribute('data-preset','compact')
                device.close()
            operator_password = secrets.token_urlsafe(32)
            page.fill('#accounts3 [name=username]', 'testoperator')
            page.select_option('#accounts3 [name=role]', 'operator')
            page.fill('#accounts3 [name=password]', operator_password)
            page.click('#accounts3 button[type=submit]')
            expect(page.locator('#accounts3 li').filter(has_text='testoperator')).to_be_visible()
            page.click('#logout')
            page.fill('#username', 'testoperator')
            page.fill('#password', operator_password)
            page.click('#submit')
            expect(page.locator('#viewer')).to_be_visible()
            page.click('header nav a[href="#monitor"]')
            expect(page.locator('#monitor')).to_be_visible()
            for selector in ('#applications', '#topology', '#incident-timeline'):
                expect(page.locator(selector)).to_be_hidden()
            page.click('header nav a[href="#dashboard"]')
            expect(page.locator('#viewer')).to_contain_text('Operator')
            page.click('#insights3 summary')
            expect(page.locator('#summary3')).to_contain_text('Daily health report')
            expect(page.locator('#accounts3')).to_be_hidden()
            expect(page.locator('#remote-access')).to_be_hidden()
        finally:
            login.terminate()
            login.wait(timeout=10)
        browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)

subprocess.run([sys.executable, 'tests/browser_applications.py'], check=True)
