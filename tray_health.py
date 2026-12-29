"""Summarize cached monitor evidence without probing or exposing service details."""
import time

MESSAGES = {
    'starting': 'Starting local monitor',
    'waiting': 'Some readings are unavailable or paused',
    'healthy': 'Monitoring normally',
    'attention': 'A monitored condition needs attention',
    'outage': 'A monitored service outage is confirmed',
    'stopping': 'Stopping local monitor',
}
WARNINGS = {'attention', 'outage'}


def status(pet, now=None):
    station = pet.station
    fresh_host = pet.current_vitals().get('hostFresh')
    if now is None:
        now = time.time()
    with station.lock:
        if not station.last_check:
            return 'starting'
        if not station.persist or not 0 <= now - station.last_check < 90:
            return 'waiting'
        waiting = not fresh_host
        for name in station.specs:
            check = station.services.get(name, {})
            if check.get('maintenance') or check.get('ok') is None:
                waiting = True
            elif station.incidents.get(name, {}).get('since'):
                return 'outage'
            elif check['ok'] is False:
                waiting = True
        if set(station.alerts).difference(station.unconfirmed_alerts):
            return 'attention'
        return 'waiting' if waiting else 'healthy'


def notification(previous, current):
    if previous == current or previous == 'starting':
        return None
    if current in WARNINGS:
        return MESSAGES[current]
    if previous in WARNINGS and current == 'healthy':
        return MESSAGES['healthy']
    return None
