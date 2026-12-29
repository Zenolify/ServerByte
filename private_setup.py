"""Guide a private browser sign-in launch without storing credentials."""
import getpass
import os
import sys
import warnings

import server
from settings_env import setting


def choose(prompt, ask):
    return ask(prompt + ' [y/N] ').strip().lower() in ('y', 'yes')


def prepare(cfg, *, ask=input, hidden=getpass.getpass):
    cfg = {**cfg, 'privateAccess': True, 'browserLogin': True}
    credentials = {}

    def credential(key, prompt):
        current = setting(key)
        credentials['SERVERBYTE_' + key] = current if current is not None else hidden(prompt)

    print('Use independent random passwords from your password manager (32–128 URL-safe characters).')
    credential('VIEW_PASSWORD', 'Viewer password: ')
    use_admin = setting('ADMIN_PASSWORD') is not None or choose('Enable the local admin account for this run?', ask)
    if use_admin:
        credential('ADMIN_PASSWORD', 'Local admin password: ')

    factor_enabled = cfg.get('browserTotp', False)
    if type(factor_enabled) is not bool:
        raise ValueError('browserTotp must be a boolean')
    if not factor_enabled:
        cfg['browserTotp'] = (setting('VIEW_TOTP_SECRET') is not None
                              or choose('Require an authenticator code for this run?', ask))
    if cfg['browserTotp']:
        print('Use separate unpadded Base32 secrets in your authenticator and ServerByte.')
        credential('VIEW_TOTP_SECRET', 'Viewer authenticator secret: ')
        if use_admin:
            credential('ADMIN_TOTP_SECRET', 'Local admin authenticator secret: ')

    print('Keep loopback unless private DNS, HTTPS and access rules are already verified.')
    print('See docs/security5.md for the private hostname checklist.')
    if choose('Use an existing verified private HTTPS hostname?', ask):
        host = ask('Exact private hostname (blank keeps the configured name): ').strip()
        if host:
            if cfg.get('cloudflareAccess') and host != cfg.get('privateHost'):
                raise ValueError('Review the Access application for a new hostname before changing it.')
            cfg['privateHost'] = host
        if not cfg.get('privateHost'):
            raise ValueError('Enter the exact private DNS hostname')
    else:
        cfg.pop('privateHost', None)
        cfg.pop('cloudflareAccess', None)

    os.environ.update(credentials)
    server.Access(cfg)
    return cfg


def main():
    if not sys.stdin.isatty():
        sys.exit('Run this launcher in an interactive local terminal.')
    with warnings.catch_warnings():
        # Abort if the terminal cannot hide the secret.
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            server.main(browser_setup=prepare)
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
            sys.exit('Private sign-in setup cancelled.')
        except (OSError, ValueError):
            sys.exit('Could not launch private sign-in. Check your configuration, credentials and docs/security5.md.')


if __name__ == '__main__':
    main()
