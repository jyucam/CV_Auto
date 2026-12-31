from chatproxy_core.cli import proxy_cli
from chatproxy_core.queue import QueueConfig

from .adapter import CHANNEL, MODEL, MuseSideChatBackend, default_profile_name, selector_path


def main():
    return proxy_cli(MuseSideChatBackend, service='muse-proxy', model=MODEL, port=8801, live_config=QueueConfig(),
                     selectors_path=selector_path, profile_name=default_profile_name, channel=CHANNEL, probe_attachment=True)


if __name__ == '__main__':
    raise SystemExit(main())
