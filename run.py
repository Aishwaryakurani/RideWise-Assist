"""Entry point to launch the RideWise Assist web server."""

from ridewise_assist.config import get_settings
from ridewise_assist.web import create_app


def main() -> None:
    settings = get_settings()
    app = create_app()
    app.run(
        host=settings.flask_host,
        port=settings.flask_port,
        debug=settings.flask_debug,
    )


if __name__ == "__main__":
    main()
