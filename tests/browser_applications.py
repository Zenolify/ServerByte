"""Application pages smoke test with deterministic readings and a disposable monitor."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


now = int(time.time())
services = {
    'Media': dict(kind='jellyfin', activity={'streams': 0, 'transcoding': 0},
                  launchUrl='http://127.0.0.1:8096/'),
    'Media Backup': dict(kind='jellyfin', activity={'streams': 2}, launchUrl='javascript:alert(1)'),
    'Snapshots': dict(kind='kopia', activity={'lastBackup': now - 60, 'backupAgeSeconds': 60}),
    'Photos': dict(kind='immich', immichBackupCheck='Snapshots', activity={'photos': 4, 'videos': 3, 'storageBytes': 20_000}),
    'Game': dict(kind='minecraft', activity={'playersOnline': 0, 'playersMax': 10, 'version': '1.21.4'}),
}
requests = []


def monitor(route):
    response = route.fetch()
    payload = response.json()
    payload.update(
        lastCheck=now, docker='Connected', dockerInventoryAt=now,
        containers={'media <img src=x>': dict(state='running', status='Up 2 minutes', cpu='0.00%',
                                              memory='2MiB / 256MiB', network='10kB / 20kB')},
        services={name: dict(ok=True, ms=7, detail='Online', incident={}, **item) for name, item in services.items()},
    )
    def intelligence(status, ms, availability):
        return dict(status=status, readiness={'state': status}, dependencies=[],
                    latency={'state': 'normal' if ms is not None else 'unknown', 'currentMs': ms},
                    reliability={'availabilityPercent': availability, 'checks': 20, 'outages': 1})

    payload['intelligence']['services']['services'] = {
        'Media': intelligence('ready', 7, 95), 'Media Backup': intelligence('unknown', None, None),
    }
    route.fulfill(response=response, json=payload)


def history(route):
    query = parse_qs(urlsplit(route.request.url).query)
    kind = query['kind'][0]
    service = query.get('service', ['Media'])[0]
    requests.append((kind, service))
    route.fulfill(json=dict(
        start=now - 3600, end=now, maxGap=30,
        points=[] if kind == 'docker' else [[now - 30, 9], [now - 15, None], [now, 7]],
        events=[dict(at=now, service=service, title='Back online')], services=[service],
        eventLimit=30, retentionDays=30,
    ))


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    config = Path(tmp) / 'home.json'
    config.write_text(json.dumps({'services': {}}))
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))}
    env.update(SERVERBYTE_CONFIG=str(config), SERVERBYTE_DATA_DIR=tmp)
    server = subprocess.Popen([sys.executable, 'server.py', '--port', '0'], env=env, stdout=subprocess.PIPE, text=True)
    try:
        url = server.stdout.readline().strip().split()[-1]
        browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH'))
        page = browser.new_page(viewport={'width': 900, 'height': 600})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/api/state?view=monitor', monitor)
        page.route('**/api/application-history?**', history)
        page.goto(url + '/#monitor')
        apps = page.locator('#applications')
        detail = apps.locator('#application-page')
        graphs = apps.locator('.application-graphs')
        expect(apps).to_be_visible()
        expect(detail).to_be_hidden()
        assert not requests

        apps.get_by_role('button', name='Jellyfin').click()
        expect(detail.get_by_role('heading', name='Jellyfin')).to_be_visible()
        expect(detail.get_by_role('link', name='Open Media')).to_have_attribute('rel', 'noopener noreferrer')
        expect(detail.locator('.application-history')).to_contain_text('Back online')
        expect(detail.locator('.application-facts')).to_contain_text('95%')
        graphs.scroll_into_view_if_needed()
        expect(graphs.get_by_role('img', name='Check response time over the last hour')).to_be_visible()
        assert graphs.locator('.application-chart-line').first.get_attribute('d').count('M') == 2
        expect(graphs.get_by_role('img', name='Active streams over the last hour')).to_be_visible()
        expect(graphs.get_by_text('0', exact=True)).to_be_visible()
        apps.get_by_label('Service', exact=True).select_option('Media Backup')
        expect(detail.get_by_role('link', name='Open Media Backup')).to_have_count(0)
        expect(detail.locator('.application-snapshot')).to_contain_text('Waiting for a fresh check')

        apps.get_by_role('button', name='Immich').click()
        expect(detail.locator('.application-facts')).to_contain_text('Snapshots · Online')
        expect(detail.get_by_text('Failed jobs', exact=True).locator('..').locator('dd')).to_have_text('Unavailable')
        graphs.scroll_into_view_if_needed()
        expect(graphs.get_by_role('img', name='Library storage over the last hour')).to_be_visible()

        apps.get_by_role('button', name='Minecraft').click()
        expect(detail.locator('.application-facts')).to_contain_text('1.21.4')
        graphs.scroll_into_view_if_needed()
        expect(graphs.get_by_role('img', name='Players online over the last hour')).to_be_visible()

        apps.get_by_role('button', name='Docker').click()
        expect(detail.get_by_role('table', name='Container inventory')).to_contain_text('media <img src=x>')
        expect(detail.locator('img')).to_have_count(0)
        graphs.scroll_into_view_if_needed()
        expect(graphs.get_by_role('img', name='Running containers over the last hour')).to_be_visible()
        expect(graphs.get_by_role('img', name='media <img src=x> CPU over the last hour')).to_be_visible()

        apps.get_by_role('heading', name='Applications', exact=True).scroll_into_view_if_needed()
        page.evaluate('window.scrollTo(0, 0)')
        expect(graphs.locator('svg')).to_have_count(0)
        page.locator('header nav a[href="#dashboard"]').click()
        expect(apps).to_be_hidden()
        assert {(kind, service) for kind, service in requests} == {
            ('jellyfin', 'Media'), ('jellyfin', 'Media Backup'), ('immich', 'Photos'),
            ('minecraft', 'Game'), ('docker', 'Media'),
        }
        assert not errors, errors
        browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
