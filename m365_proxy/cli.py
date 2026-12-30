from chatproxy_core.cli import proxy_cli
from chatproxy_core.queue import QueueConfig

from .adapter import CHANNEL, MODEL, PROFILE, CopilotWebBackend, selector_path


def main():
    return proxy_cli(CopilotWebBackend, service='copilot-proxy', model=MODEL, port=8802,
                     live_config=QueueConfig(max_prompt_chars=8_000), selectors_path=selector_path,
                     profile_name=PROFILE, channel=CHANNEL)


if __name__ == '__main__':
    raise SystemExit(main())
