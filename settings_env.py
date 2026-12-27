"""Read settings without copying credentials into the process environment."""
import os


def setting(name, default=None):
    return os.environ.get('SERVERBYTE_' + name, os.environ.get('FROSTBYTE_' + name, default))
