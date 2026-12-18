"""Installer configuration; no defaults point at an existing deployment."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
DATA_DIR = Path(os.environ.get('NEXAS_DATA_DIR', './data')).resolve()
PUBLIC_URL = os.environ.get('PUBLIC_URL', 'https://social.example.com').rstrip('/')
ACCOUNT_ID = os.environ.get('INSTAGRAM_ACCOUNT_ID', '')
APP_ID = os.environ.get('INSTAGRAM_APP_ID', '')
PARENT_APP_ID = os.environ.get('META_PARENT_APP_ID', '')
OWNER_ID = os.environ.get('TELEGRAM_OWNER_ID') or os.environ.get('NEXAS_OWNER_ID', 'owner')
USERNAME = os.environ.get('INSTAGRAM_USERNAME', '').lstrip('@')
BOT_USERNAME = os.environ.get('TELEGRAM_BOT_USERNAME', '')
PROFILE = 'standalone'
GRAPH_VERSION = os.environ.get('META_GRAPH_VERSION', 'v27.0')
