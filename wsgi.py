import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    # The Werkzeug debugger allows arbitrary code execution, so it is only
    # switched on when APP_ENV=development, and the dev server binds to
    # localhost unless DEV_SERVER_HOST says otherwise (e.g. 0.0.0.0 inside a
    # dev container). Production runs gunicorn (see Dockerfile), not this.
    is_development = os.environ.get("APP_ENV", "production").strip().lower() == "development"
    host = os.environ.get("DEV_SERVER_HOST", "127.0.0.1")
    app.run(debug=is_development, host=host, port=5000)  # nosec B104 - host is opt-in via DEV_SERVER_HOST
