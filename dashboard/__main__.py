import logging

import uvicorn

from dashboard import config


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config.check()
    uvicorn.run(
        "dashboard.app:app",
        host="0.0.0.0",
        port=config.PORT,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level="warning" if config.PRODUCTION else "info",
    )


if __name__ == "__main__":
    main()
