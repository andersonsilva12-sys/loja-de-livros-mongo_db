from routes import app
import os

if __name__ == '__main__':
    debug_enabled = os.getenv("FLASK_DEBUG", "").lower() in ("1", "true", "yes")
    is_production = os.getenv("FLASK_ENV", "").lower() == "production"
    app.run(debug=debug_enabled and not is_production)
