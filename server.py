import argparse
import base64
import hmac
import re
import json
import os
import socket
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import integrations
from station import Station

from pet import Pet


ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / 'public'


class Access:
    """Authenticate every request when private viewing is enabled, including assets."""
    def __init__(self, cfg):
        enabled = cfg.get('privateAccess', False)
        self.host = cfg.get('privateHost')
        self.viewer = self.admin = None
        if type(enabled) is not bool:
            raise ValueError('privateAccess must be a boolean')
        viewer = os.getenv('FROSTBYTE_VIEW_PASSWORD')
        admin = os.getenv('FROSTBYTE_ADMIN_PASSWORD')
        if not enabled:
            if 'privateHost' in cfg or viewer is not None or admin is not None:
                raise ValueError('Set privateAccess to true before configuring dashboard access')
            return
        if 'privateHost' in cfg:
            label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
            if (not isinstance(self.host, str) or len(self.host) > 253
                    or not re.fullmatch(rf'(?:{label}\.)+[a-z]{{2,63}}', self.host)
                    or self.host.endswith('.localhost')):
                raise ValueError('privateHost must be an exact lowercase private DNS name')
        self.viewer = self.credential('viewer', viewer)
        if admin is not None:
            if admin == viewer:
                raise ValueError('Dashboard passwords must be different')
            self.admin = self.credential('admin', admin)

    @staticmethod
    def credential(user, password):
        if not password or not re.fullmatch('[a-zA-Z0-9_-]{32,128}', password):
            raise ValueError(f'Set a random 32–128 character URL-safe {user} password in the environment')
        return base64.b64encode(f'{user}:{password}'.encode('ascii'))

    def role(self, header):
        if self.viewer is None:
            return 'admin'
        scheme, _, value = header.partition(' ')
        if scheme.lower() == 'basic':
            supplied = value.encode('latin-1')
            if hmac.compare_digest(self.viewer, supplied):
                return 'viewer'
            if self.admin and hmac.compare_digest(self.admin, supplied):
                return 'admin'
        return None


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, pet, access, **kwargs):
        self.access = access
        self.pet = pet
        super().__init__(*args, directory=str(PUBLIC), **kwargs)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode('utf-8', 'replace')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        # The default handler logs raw request targets, including query strings.
        pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; style-src 'self' 'unsafe-inline'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        super().end_headers()

    def parse_request(self):
        if not super().parse_request():
            return False
        port = self.server.server_port
        host = self.headers.get('Host', '')
        private = host == self.access.host
        expected = ('https://' if private else 'http://') + host
        origins = self.headers.get_all('Origin', [])
        sites = self.headers.get_all('Sec-Fetch-Site', [])
        if (self.headers.get_all('Host') != [host]
                or (not private and host not in (f'127.0.0.1:{port}', f'localhost:{port}'))
                or not self.path.startswith('/') or self.headers.defects
                or len(self.headers.get_all('Authorization', [])) > 1
                or sites and sites not in (['same-origin'], ['none'])
                or origins and origins != [expected]
                or any(h.lower().startswith(('forwarded', 'x-forwarded-', 'x-real-ip', 'cf-'))
                       for h in self.headers)):
            self.send_error(403)
            return False
        role = self.access.role(self.headers.get('Authorization', ''))
        if role is None:
            self.send_response(401)
            self.send_header('WWW-Authenticate', 'Basic realm="FrostByte"')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return False
        self.viewer = role == 'viewer'
        path = urlsplit(self.path).path
        if ((private and not self.viewer)
                or (self.command == 'POST' and origins != [expected])
                or (self.viewer and (self.command not in ('GET', 'HEAD')
                                     or path not in ('/', '/index.html', '/app.js', '/style.css',
                                                     '/scene.js', '/snowman.png', '/favicon.ico',
                                                     '/api/state', '/api/history', '/api/summary')))):
            self.send_error(403)
            return False
        return True

    def viewer_state(self, view):
        # Never request inventory or load the developer view for a viewer.
        state = self.pet.station.snapshot('monitor' if view == 'monitor' else 'pet')
        pet = self.pet.snapshot()
        settings = {k: state['settings'][k] for k in ('name', 'theme', 'hat', 'cpu', 'ram', 'disk')}
        services = {}
        for name, row in state['services'].items():
            incident = row['incident']
            services[name] = {k: row[k] for k in ('ok', 'ms', 'detail', 'maintenance',
                                                   'maintenanceWindow') if k in row}
            services[name]['activity'] = {k: v for k, v in row['activity'].items()
                                          if type(v) in (bool, int, float) and k in (
                                              'streams', 'transcoding', 'assets', 'newAssets', 'storageBytes',
                                              'failedJobs', 'activeJobs', 'jobsUnavailable', 'lastSync',
                                              'syncFailures', 'certificateDays', 'spotifyConfigured', 'ageSeconds',
                                              'playersOnline', 'playersMax', 'lastBackup',
                                              'backupAgeSeconds', 'syncPercent')}
            version = row['activity'].get('version')
            if isinstance(version, str) and re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,3}){1,2}', version):
                services[name]['activity']['version'] = version
            services[name]['incident'] = {k: incident[k] for k in ('since', 'outageSeconds', 'lastOutageSeconds')
                                           if k in incident}
        return dict(readOnly=True, vitals=pet['vitals'], pokes=pet['pokes'], notes=[],
                    recovery={'resting': pet['recovery']['resting']}, services=services, settings=settings,
                    progress=state['progress'], system=state['system'], alerts=state['alerts'],
                    unconfirmedAlerts=state['unconfirmedAlerts'],
                    persisted=state['persisted'], lastCheck=state['lastCheck'], network=state.get('network', []),
                    drives=state.get('drives', {}), containers={}, peers={}, docker='Unavailable')

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/state':
            view = parse_qs(urlsplit(self.path).query).get('view', ['all'])[0]
            if view not in ('pet', 'monitor', 'developer', 'all'):
                self.send_error(400)
                return
            if self.viewer:
                state = self.viewer_state(view)
            else:
                if view in ('monitor', 'all'):
                    self.pet.station.request_inventory()
                state = {**self.pet.snapshot(), **self.pet.station.snapshot(view)}
            if not state['vitals']['hostFresh'] and 'network' in state:
                state['network'] = [None, None]
            self.send_json(state)
        elif path == '/api/summary':
            v = self.pet.current_vitals()
            self.send_json(dict(cpu=v['cpuPercent'], ram=v['memoryPercent'], disk=v['diskPercent'],
                                services=self.pet.station.healthy_count()))
        elif path == '/api/history':
            days = parse_qs(urlsplit(self.path).query).get('days', ['1'])[0]
            if days in ('1', '7', '30'):
                self.send_json(self.pet.station.history(int(days)))
            else:
                self.send_error(400)
        elif path == '/api/report':
            self.send_json(dict(summary=self.pet.station.report(), diagnostics=self.pet.diagnostics(),
                                events=self.pet.station.snapshot('developer')['events']))
        elif path == '/api/diagnostics':
            self.send_json(self.pet.diagnostics())
        elif path == '/api/diagnostic-report':
            report = self.pet.latest_report()
            self.send_json(report or {'error': 'No recent report'}, 200 if report else 404)
        elif path.startswith('/api/'):
            self.send_json({'error': 'Unknown API route'}, 404)
        else:
            super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == '/api/poke':
            self.send_json({'pokes': self.pet.poke()})
        elif path in ('/api/simulate', '/api/demo'):
            self.send_json(self.pet.start_demo())
        elif path in ('/api/settings', '/api/ask', '/api/recover'):
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4096 or self.headers.get_content_type() != 'application/json':
                    raise ValueError('Send a small JSON object')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('Expected an object')
                station = self.pet.station
                if path == '/api/settings':
                    self.send_json(station.configure(body))
                elif path == '/api/ask':
                    self.send_json(dict(message=station.report(str(body.get('question', ''))[:500])))
                elif body.get('confirm') is True and isinstance(body.get('name'), str):
                    self.send_json(dict(message=station.recover(body['name'], manual=True)))
                else:
                    raise ValueError('Explicit confirmation required')
            except (TypeError, ValueError) as error:
                self.send_json({'error': str(error)}, 400)
        else:
            self.send_json({'error': 'Unknown API route'}, 404)

    def list_directory(self, path):
        self.send_error(404)


class DashboardServer(ThreadingHTTPServer):
    def server_bind(self):
        if os.name == 'nt':
            # Windows SO_REUSEADDR can allow a second server on an active port.
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser(description='Run the Frostbyte snow globe.')
    parser.add_argument('--host', default='127.0.0.1', choices=['127.0.0.1'])
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--note-interval', type=int, default=60)
    parser.add_argument('--docker-warmup', type=int, default=0, metavar='SECONDS')
    parser.add_argument('--require-config', action='store_true')
    args = parser.parse_args()
    if not 0 <= args.docker_warmup <= 1800:
        parser.error('--docker-warmup must be between 0 and 1800 seconds')
    if args.note_interval < 1:
        parser.error('--note-interval must be at least one second')

    cfg = integrations.config(require_file=args.require_config)
    access = Access(cfg)
    pet = Pet(Path(os.environ.get('FROSTBYTE_DATA_DIR', ROOT / '.data')))
    pet.station = Station(pet, cfg, docker_warmup=args.docker_warmup)
    with DashboardServer((args.host, args.port), partial(Handler, pet=pet, access=access)) as server:
        threading.Thread(target=pet.sample_loop, args=(pet.station.pulse,), daemon=True).start()
        for target in (pet.station.run, pet.station.background):
            threading.Thread(target=target, daemon=True).start()
        threading.Thread(target=pet.note_loop, args=(args.note_interval,), daemon=True).start()
        if pet.trigger.key:
            threading.Thread(target=pet.trigger.run_loop, daemon=True).start()
        print(f'Frostbyte is listening at http://{args.host}:{server.server_port}', flush=True)
        try:
            server.serve_forever(poll_interval=2)
        except KeyboardInterrupt:
            pass
        finally:
            pet.stop.set()


if __name__ == '__main__':
    main()
