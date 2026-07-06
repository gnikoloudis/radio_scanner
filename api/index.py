import sys
import os

# Append the project root to the sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.frontend.app import app

# Vercel reads the app/handler variable
handler = app
