#!/usr/bin/env python
"""
BLOODCY — Smart Blood Emergency Coordination System
Application Entry Point
"""
from app import app

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True)
