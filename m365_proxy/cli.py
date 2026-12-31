from chatproxy_core.cli import proxy_cli
from chatproxy_core.queue import QueueConfig

from .adapter import MODEL, CopilotWebBackend, default_channel, default_profile_name, selector_path


def main():
    return proxy_cli(CopilotWebBackend, service='copilot-proxy', model=MODEL, port=8802,
                     live_config=QueueConfig(max_prompt_chars=8_000), selectors_path=selector_path,
                     profile_name=default_profile_name, channel=default_channel())


if __name__ == '__main__':
    raise SystemExit(main())
