"""Print the saved-assistant body for the Vapi dashboard or API."""

from __future__ import annotations

import json

from app.services.voice.prompt import build_assistant_body


def main() -> None:
    body = build_assistant_body(server_url="https://YOUR_PUBLIC_HOST/webhooks/vapi")
    print(json.dumps(body, indent=2))


if __name__ == "__main__":
    main()
