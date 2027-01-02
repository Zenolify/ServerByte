"""Opt-in administration of explicitly named containers on the local engine."""

import json
import re
import time

ACTIONS = {'start', 'stop', 'restart', 'limits'}
MAX_CONTAINERS = 12
REFRESH_SECONDS = 45
LOG_QUERY_LIMIT = 120
LOG_LINE_LIMIT = 600
MANAGED_BUSY = ':managed-docker'
NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,120}')
CID = re.compile(r'[a-f0-9]{64}')
IMAGE_ID = re.compile(r'sha256:[a-f0-9]{64}')
# An image argument must be a local tag reference or a simple image name.
TAG = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,254}')
STATES = {'created', 'restarting', 'running', 'removing', 'paused', 'exited', 'dead'}
HEALTH = {'none', 'starting', 'healthy', 'unhealthy'}
INSPECT = ('inspect', '--type', 'container', '--format',
           '[{{json .Id}},{{json .Name}},{{json .State.Status}},'
           '{{if .State.Health}}{{json .State.Health.Status}}{{else}}"none"{{end}},'
           '{{json .RestartCount}},{{json .HostConfig.NanoCpus}},'
           '{{json .HostConfig.CpuQuota}},{{json .HostConfig.CpuPeriod}},'
           '{{json .HostConfig.Memory}},{{json .Config.Image}},{{json .Image}}]')
IMAGE_INSPECT = ('image', 'inspect', '--format', '{{json .Id}}')
LOGS = ('logs', '--tail', '60')
CONTROL_CHARS = re.compile(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]')
SECRET_LINE = re.compile(
    r'authorization|bearer\s|cookie|(?:password|passwd|passphrase|secret|token|credential|api[_-]?key|'
    r'private[_ -]?key|access[_ -]?key|client[_ -]?secret|session[_-]?id)(?:["\x27]?\s*[:=]|=)|'
    r'-----BEGIN|-----END|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.|'
    r'\b(?:gh[pousr]_|github_pat_|sk-[A-Za-z0-9_-]|xox[baprs]-|AKIA[A-Z0-9])|'
    r'://[^\s]+@|[?&][^\s=&]+=', re.I)
PRIVATE_KEY_BOUNDARY = re.compile(r'-----\s*(BEGIN|END).*?PRIVATE KEY', re.I)
ENCODED_RUN = re.compile(r'[A-Za-z0-9+/_=-]{24,}')


def _valid_cpus(cpus):
    return type(cpus) in (int, float) and 0.1 <= cpus <= 64 and round(cpus, 2) == cpus


def _valid_memory(memory):
    return type(memory) is int and 16 <= memory <= 262144


def allowed_command(args):
    """Validate exact argv combinations before using the shared local CLI."""
    if not args or any(not isinstance(arg, str) for arg in args):
        return False
    *prefix, target = args
    prefix = tuple(prefix)
    if prefix == INSPECT:
        return bool(NAME.fullmatch(target))
    if prefix == IMAGE_INSPECT:
        return bool(TAG.fullmatch(target))
    if not CID.fullmatch(target):
        return False
    if prefix in (LOGS, ('stop',)):
        return True
    if len(prefix) != 7 or prefix[0] != 'update' or prefix[1::2] != ('--cpus', '--memory', '--memory-swap'):
        return False
    cpus, memory, swap = prefix[2::2]
    if not re.fullmatch(r'[0-9]{1,2}\.[0-9]{2}', cpus) or not re.fullmatch(r'[0-9]{2,6}m', memory):
        return False
    return memory == swap and _valid_cpus(float(cpus)) and _valid_memory(int(memory[:-1]))


def validate(cfg):
    policy = cfg.get('managedDocker', {})
    if not isinstance(policy, dict) or policy.keys() - {'containers'}:
        raise ValueError('managedDocker must be an object with a containers mapping')
    containers = policy.get('containers', {})
    if not isinstance(containers, dict) or len(containers) > MAX_CONTAINERS:
        raise ValueError(f'managedDocker.containers must map up to {MAX_CONTAINERS} names')
    for name, spec in containers.items():
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError('Invalid managed Docker container name')
        if not isinstance(spec, dict) or spec.keys() - {'actions', 'logs'} or type(spec.get('logs', False)) is not bool:
            raise ValueError('Managed Docker container options are actions and a boolean logs flag')
        actions = spec.get('actions', [])
        if (not isinstance(actions, list) or len(actions) > len(ACTIONS)
                or any(not isinstance(action, str) or action not in ACTIONS for action in actions)
                or len(set(actions)) != len(actions)):
            raise ValueError('Managed Docker actions must be distinct start, stop, restart or limits values')


def _inspect(docker, name):
    fields = json.loads(docker(*INSPECT, name))
    if not isinstance(fields, list) or len(fields) != 11:
        raise ValueError('Invalid Docker container inspection')
    cid, canonical, state, health, count, nano, quota, period, memory, ref, image = fields
    if (not isinstance(cid, str) or not CID.fullmatch(cid) or canonical != '/' + name
            or not isinstance(state, str) or state not in STATES
            or not isinstance(health, str) or health not in HEALTH
            or not isinstance(ref, str)
            or not isinstance(image, str) or not IMAGE_ID.fullmatch(image)
            or any(type(value) is not int for value in (count, nano, quota, period, memory))
            or min(count, nano, memory) < 0):
        raise ValueError('Invalid Docker container inspection')
    cpus = nano / 1_000_000_000 if nano else quota / (period or 100000) if quota > 0 else None
    return cid, ref, image, dict(
        state=state, health=health, restartCount=count,
        cpus=cpus, memoryMiB=round(memory / (1024 * 1024), 2) if memory else None)


def _local_image(docker, ref, image):
    final_component = ref.rsplit('/', 1)[-1]
    if not TAG.fullmatch(ref) or ref.startswith('sha256:') or re.fullmatch(r'[a-f0-9]{12,64}', final_component):
        return 'not-applicable'
    try:
        local = json.loads(docker(*IMAGE_INSPECT, ref))
    except (OSError, ValueError):
        return 'unavailable'
    if not isinstance(local, str) or not IMAGE_ID.fullmatch(local):
        return 'unavailable'
    return 'current' if local == image else 'changed'


def _redact_logs(raw, query):
    # Redact complete lines that carry credential markers. A tail may start
    # halfway into a secret, so also mask long opaque strings and PEM bodies.
    result = []
    in_key = False
    total = 0
    for raw_line in raw.split('\n')[-60:]:
        boundary = PRIVATE_KEY_BOUNDARY.search(raw_line)
        if boundary:
            in_key = boundary.group(1).upper() == 'BEGIN'
        line = CONTROL_CHARS.sub(' ', raw_line)
        if in_key or boundary or SECRET_LINE.search(line):
            line = '[redacted]'
        else:
            line = ENCODED_RUN.sub('[redacted]', line)
        line = line[:LOG_LINE_LIMIT]
        if query not in line.casefold() or total + len(line) > 12_000:
            continue
        result.append(line)
        total += len(line)
    return result


class ManagedDocker:
    def __init__(self, station):
        self.station = station
        self.specs = station.cfg.get('managedDocker', {}).get('containers', {})
        self.rows = {}
        self.restarts = {}
        self.next_refresh = 0
        self.refreshing = False

    def _conflict(self, name):
        return any(spec.get('container') == name and (spec.get('policy') in {'auto', 'approve'} or spec.get('restartAt'))
                   for spec in self.station.specs.values())

    def snapshot(self):
        """Schedule one bounded sample only when the admin opens the panel."""
        station = self.station
        with station.lock:
            warming = station.warming_up()
            if (self.specs and not self.refreshing and self.next_refresh <= time.monotonic()
                    and not station.pet.stop.is_set() and not warming):
                self.refreshing = True
                try:
                    station._spawn(self._refresh)
                except RuntimeError:
                    self.refreshing = False
                    self.next_refresh = time.monotonic() + REFRESH_SECONDS
            return {
                'warmingUp': warming,
                'refreshing': self.refreshing,
                'containers': [
                    dict(self.rows.get(name, {'state': 'checking'}),
                         name=name, logs=spec.get('logs', False),
                         actions=[] if self._conflict(name) else spec.get('actions', [])[:],
                         recoveryConflict=self._conflict(name))
                    for name, spec in self.specs.items()
                ],
            }

    def _refresh(self):
        from integrations import docker

        gathered = {}
        try:
            for name in self.specs:
                if self.station.pet.stop.is_set():
                    break
                try:
                    cid, ref, image, row = _inspect(docker, name)
                except (OSError, ValueError, OverflowError):
                    gathered[name] = {'state': 'unavailable'}
                    continue
                row['imageUpdate'] = _local_image(docker, ref, image)
                row['restartLoop'] = self._restart_loop(name, cid, row)
                gathered[name] = row
        finally:
            with self.station.lock:
                self.rows = gathered
                self.refreshing = False
                self.next_refresh = time.monotonic() + REFRESH_SECONDS

    def _restart_loop(self, name, cid, row):
        now = time.monotonic()
        count = row['restartCount']
        previous = self.restarts.get(name)
        history = previous[2] if previous and previous[0] == cid and count >= previous[1] else []
        history = [(at, repeats) for at, repeats in history if now - at <= 300]
        if previous and previous[0] == cid and count > previous[1]:
            history.append((now, count - previous[1]))
        self.restarts[name] = (cid, count, history)
        return row['state'] == 'restarting' or sum(repeats for _, repeats in history) >= 3

    def act(self, body):
        from integrations import docker, inspect_identity

        if not isinstance(body, dict):
            raise ValueError('Invalid Docker request')
        action, name = body.get('action'), body.get('name')
        if not isinstance(name, str) or name not in self.specs or not isinstance(action, str):
            raise ValueError('Container is not allowlisted')
        station = self.station
        spec = self.specs[name]
        if action == 'logs':
            query = body.get('query', '')
            if not spec.get('logs'):
                raise ValueError('Logs are disabled for this container')
            if not isinstance(query, str) or len(query) > LOG_QUERY_LIMIT:
                raise ValueError('Log search must be 120 characters or fewer')
            if station.pet.stop.is_set() or station.warming_up():
                raise ValueError('Docker is unavailable during startup or shutdown')
            try:
                identity = inspect_identity(name)
                raw = docker(*LOGS, identity.container_id)
            except OSError:
                raise RuntimeError('Container logs are unavailable') from None
            return {'lines': _redact_logs(raw, query.strip().casefold())}
        if action not in spec.get('actions', []) or body.get('confirm') is not True:
            raise ValueError('An allowed Docker action requires confirmation')
        if action == 'limits':
            cpus, memory = body.get('cpus'), body.get('memoryMiB')
            if not _valid_cpus(cpus) or not _valid_memory(memory):
                raise ValueError('Enter 0.10–64 CPUs and 16–262144 MiB RAM')
        with station.lock:
            if self._conflict(name):
                raise ValueError('Existing service recovery owns this container')
            if station.busy or station._recovery_busy:
                raise ValueError('A Docker action or service recovery is already in progress')
            if station.pet.stop.is_set() or station.warming_up():
                raise ValueError('Docker is unavailable during startup or shutdown')
            station.busy.add(MANAGED_BUSY)
        try:
            identity = inspect_identity(name)
            permitted = {
                'start': {'created', 'exited'}, 'stop': {'running', 'restarting'},
                'restart': {'running'}, 'limits': {'created', 'exited', 'running'},
            }
            if identity.status not in permitted[action]:
                raise ValueError('The current container state does not allow this action')
            if inspect_identity(name) != identity or station.pet.stop.is_set():
                raise ValueError('The container changed or the server is stopping')
            if action == 'limits':
                amount = f'{memory}m'
                docker('update', '--cpus', f'{cpus:.2f}', '--memory', amount, '--memory-swap', amount,
                       identity.container_id)
            else:
                docker(action, identity.container_id)
            return {'message': 'Docker action completed.'}
        except OSError:
            raise RuntimeError('Docker action failed. Check engine access and container state.') from None
        finally:
            with station.lock:
                station.busy.discard(MANAGED_BUSY)
                station._interrupted.discard(MANAGED_BUSY)
                self.next_refresh = 0
