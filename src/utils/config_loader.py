import os
import json

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def get_config_val(section: str, key: str, default=None):
    env_val = os.environ.get(f"{section}_{key}".upper())
    if env_val is not None:
        if isinstance(default, list):
            try: return json.loads(env_val)
            except: pass
        return int(env_val) if isinstance(default, int) else float(env_val) if isinstance(default, float) else env_val

    for filename in ["config_secrets.json", "config.json"]:
        path = os.path.join(BASE_DIR, filename)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    if val := json.load(f).get(section, {}).get(key):
                        return val
            except: pass
    return default
