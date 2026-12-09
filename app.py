import os
from flask import Flask, render_template
from config import config
import db
from auth import get_csrf_token, load_logged_in_user

def create_app(config_name=None):
    """Application factory for BLOODCY Flask app."""
    if config_name is None:
        config_name = os.environ.get('FLASK_ENV', 'development')
        
    app = Flask(
        __name__,
        template_folder='templates',
        static_folder='static'
    )
    
    # Load configuration
    app.config.from_object(config.get(config_name, config['default']))
    
    # Initialize SQLite database hooks and CLI commands
    db.init_app(app)
    
    # Pre-request user loader
    app.before_request(load_logged_in_user)
    
    # Context processor to make CSRF token and auth helpers available to Jinja2 templates
    @app.context_processor
    def inject_csrf_token():
        return {'csrf_token': get_csrf_token()}
    
    # Register Route Blueprints
    from routes.main import bp as main_bp
    from routes.auth import auth_bp
    from routes.requests import requests_bp
    from routes.verification import verification_bp
    from routes.rewards import rewards_bp
    from routes.certificates import certificates_bp
    from routes.notifications import notifications_bp
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(requests_bp)
    app.register_blueprint(verification_bp)
    app.register_blueprint(rewards_bp)
    app.register_blueprint(certificates_bp)
    app.register_blueprint(notifications_bp)

    # Objective 2: CLI command to trigger escalation scan manually
    @app.cli.command('check-escalation')
    def check_escalation_command():
        """Scan active blood requests and escalate pending requests."""
        from escalation import process_all_pending_escalations
        res = process_all_pending_escalations(app)
        print(f"Escalation scan completed: {res.get('requests_checked', 0)} checked, {res.get('requests_escalated', 0)} escalated.")

    # Objective 2: Start background worker if enabled and not in testing mode
    if app.config.get('AUTO_ESCALATION_ENABLED') and not app.config.get('TESTING'):
        from escalation import scheduler
        scheduler.start(app)

    # Custom Error Handlers
    @app.errorhandler(404)
    def page_not_found(e):
        return render_template('landing-login.html'), 404

    @app.errorhandler(403)
    def forbidden_access(e):
        return render_template('landing-login.html'), 403

    @app.errorhandler(500)
    def internal_server_error(e):
        return {"error": "Internal server error", "status": 500}, 500

    with app.app_context():
        # Ensure all database tables and schema migrations are applied on app startup
        db.init_db()

    return app


app = create_app()

if __name__ == '__main__':
    print("Starting BLOODCY Flask application...")
    print("Accessible locally at: http://127.0.0.1:5000/")
    app.run(host='127.0.0.1', port=5000, debug=True)
