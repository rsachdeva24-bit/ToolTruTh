"""Prepare only the container's frontend config for a shared site/API origin."""
from pathlib import Path


def prepare(root):
    config = root / 'js' / 'config.js'
    source = config.read_text()
    old = '"https://tooltruth.duckdns.org"'
    if old not in source:
        raise RuntimeError('Frontend API configuration changed; review the container build.')
    config.write_text(source.replace(old, 'window.location.origin', 1))


if __name__ == '__main__':
    prepare(Path(__file__).resolve().parents[2] / 'frontend')
