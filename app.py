# -*- coding: utf-8 -*-
"""Entry point: `python app.py` starts the local server (see README.md)."""
from gifweb import Settings, create_app

app = create_app()

if __name__ == "__main__":
    settings = Settings()
    try:
        from waitress import serve

        serve(app, host=settings.host, port=settings.port, threads=8)
    except ImportError:  # waitress is optional; fall back to Flask's dev server
        app.run(host=settings.host, port=settings.port, debug=False, threaded=True)
