"""Explicit daily Docker restarts, sharing the existing recovery worker and database."""
import sqlite3
import time

import checks
import integrations as io


def due(station, name, now):
    spec = station.specs.get(name, {})
    at = spec.get('restartAt')
    if (not at or spec.get('policy') != 'auto' or not spec.get('container')
            or not spec.get('maintenance', '').startswith(at + '-')
            or not station.persist or station.warming_up() or station.pet.stop.is_set()
            or station.incidents.get(name, {}).get('since')
            or not station.services.get(name, {}).get('maintenance')
            or not 0 <= now - station.last_check < 90
            or not 0 <= now - station.last_healthy.get(name, float('-inf')) < 120):
        return False
    local = time.localtime(now)
    day = time.strftime('%Y-%m-%d', local)
    return (time.strftime('%H:%M', local) == at and checks.scheduled(spec, now)
            and station.restart_days.get(spec['container'], '') < day)


def run(station, name):
    """Reserve one attempt before issuing a command. Never catch up after downtime."""
    with station.lock:
        if station.busy or not due(station, name, time.time()):
            return
        target = station.specs[name]['container']
        station.busy.add(name)
    try:
        identity = io.inspect_identity(target)
        verified = io.inspect_identity(target)
        with station._transaction():
            now = time.time()
            if (not due(station, name, now) or station.specs[name]['container'] != target
                    or identity != verified or identity.status != 'running'):
                return
            station.restart_days[target] = time.strftime('%Y-%m-%d', time.localtime(now))
            station.save('restart_days')
            station.event(name, 'Scheduled restart reserved', 'Daily maintenance window.')
        if station.pet.stop.is_set() or not checks.scheduled(station.specs[name], time.time()):
            return
        io.docker('restart', identity.container_id)
        with station._transaction():
            station.event(name, 'Scheduled restart requested', 'Wait for checks after maintenance.', True)
    except sqlite3.Error:
        raise
    except Exception:
        with station._transaction():
            station.event(name, 'Scheduled restart unavailable', 'Check the Docker binding and access.')
    finally:
        with station.lock:
            station.busy.discard(name)
            station._interrupted.discard(name)
