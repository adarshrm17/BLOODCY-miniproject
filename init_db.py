#!/usr/bin/env python
"""
Database Initialization Script for BLOODCY
Run directly via: python init_db.py
"""
import os
from app import create_app
import db

def main():
    app = create_app('development')
    with app.app_context():
        db_file = app.config['DATABASE']
        print(f"Target SQLite database: {db_file}")
        db.init_db(seed_demo=True)
        print("Database initialized successfully with schema and fictional demo data.")

if __name__ == '__main__':
    main()
