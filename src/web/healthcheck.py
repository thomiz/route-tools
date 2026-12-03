"""Health check run by Docker; exit code 0 is healthy, 1 unhealthy."""
import os
import sys
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8000/health"


def main() -> int:
    url = os.environ.get("HEALTH_URL", DEFAULT_URL)
    try:
        with urllib.request.urlopen(url, timeout=4) as response:
            print(response.read().decode("utf-8", "replace"))
    except Exception as error:  # any failure means the server is not answering
        print(f"Health endpoint not reachable: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
