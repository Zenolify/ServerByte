import json
import os
import re
import time
from uuid import uuid4

from local_files import checked_directory, read_bounded, regular_stat


REPORT_NAME = re.compile(r'recovery-[0-9a-f]{32}\.json')
REPORT_LIFETIME = 15 * 60
MAX_REPORTS = 5
MAX_REPORT_BYTES = 65536


class ReportCache:
    def __init__(self, path):
        self.path = path

    def reports(self):
        try:
            checked_directory(self.path)
            entries = list(self.path.iterdir())
        except OSError:
            return []
        reports = []
        for path in entries:
            if REPORT_NAME.fullmatch(path.name):
                try:
                    reports.append((path, regular_stat(path)))
                except OSError:
                    continue
        return sorted(reports, key=lambda entry: entry[1].st_mtime, reverse=True)

    def purge_expired(self):
        cutoff = time.time() - REPORT_LIFETIME
        removed = 0
        for path, metadata in self.reports():
            if metadata.st_mtime <= cutoff:
                try:
                    current = regular_stat(path)
                    if not os.path.samestat(metadata, current) or current.st_mtime > cutoff:
                        continue
                    path.unlink()
                    removed += 1
                except FileNotFoundError:
                    continue
        return removed

    def save(self, report):
        try:
            checked_directory(self.path.parent)
            self.path.mkdir(exist_ok=True)
            checked_directory(self.path)
        except OSError:
            return False
        self.purge_expired()
        if len(self.reports()) >= MAX_REPORTS:
            return False
        data = json.dumps(report).encode('utf-8')
        if len(data) > MAX_REPORT_BYTES:
            return False
        checked_directory(self.path)
        path = self.path / f'recovery-{uuid4().hex}.json'
        with path.open('xb') as output:
            output.write(data)
        return True

    def latest(self):
        cutoff = time.time() - REPORT_LIFETIME
        for path, metadata in self.reports():
            if metadata.st_mtime < cutoff:
                break
            try:
                return json.loads(read_bounded(path, MAX_REPORT_BYTES).decode('utf-8'))
            except (OSError, ValueError, RecursionError):
                continue
        return None
