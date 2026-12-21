import os

class Config:
    SECRET_KEY = 'spendwise-secret-key-change-in-production-2024'
    SQLALCHEMY_DATABASE_URI = 'sqlite:///spendwise.db'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    WTF_CSRF_ENABLED = True