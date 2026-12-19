import os
import logging
from datetime import datetime
from ..utils.config_loader import get_config_val

# Resolve config parameters
CHECK_INTERVAL = get_config_val("SETTINGS", "CHECK_INTERVAL", 90)
CAPTURE_DURATION = get_config_val("SETTINGS", "CAPTURE_DURATION", 15)
SHAZAM_RETRY_ATTEMPTS = get_config_val("SETTINGS", "SHAZAM_RETRY_ATTEMPTS", 5)
SHAZAM_RETRY_MAX_TIMEOUT = get_config_val("SETTINGS", "SHAZAM_RETRY_MAX_TIMEOUT", 30.0)
SHAZAM_RETRY_STATUSES = set(get_config_val("SETTINGS", "SHAZAM_RETRY_STATUSES", [500, 502, 503, 504,429]))
SHAZAM_QUEUE_RETRIES = get_config_val("SETTINGS", "SHAZAM_QUEUE_RETRIES", 10)
SHAZAM_QUEUE_PERIOD_SECS = get_config_val("SETTINGS", "SHAZAM_QUEUE_PERIOD_SECS", 60)
SHAZAM_QUEUE_MAX_AGE_HOURS = get_config_val("SETTINGS", "SHAZAM_QUEUE_MAX_AGE_HOURS", 24)
SKIP_CYCLES_AFTER_MATCH = get_config_val("SETTINGS", "SKIP_CYCLES_AFTER_MATCH", 2)

# Directories
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HISTORY_DIR = get_config_val("DIRECTORIES", "HISTORY_DIR", "history")
if not os.path.isabs(HISTORY_DIR):
    HISTORY_DIR = os.path.abspath(os.path.join(BASE_DIR, HISTORY_DIR))

TEMP_DIR = get_config_val("DIRECTORIES", "TEMP_DIR", "temp_audio")
if not os.path.isabs(TEMP_DIR):
    TEMP_DIR = os.path.abspath(os.path.join(BASE_DIR, TEMP_DIR))

LOG_DIR = get_config_val("DIRECTORIES", "LOG_DIR", "logs")
if not os.path.isabs(LOG_DIR):
    LOG_DIR = os.path.abspath(os.path.join(BASE_DIR, LOG_DIR))

# Redirect to writeable /tmp folder on serverless platforms (like Vercel)
if os.environ.get("VERCEL") == "1":
    HISTORY_DIR = os.path.join("/tmp", "history")
    TEMP_DIR = os.path.join("/tmp", "temp_audio")
    LOG_DIR = os.path.join("/tmp", "logs")

os.makedirs(HISTORY_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

def get_log_filename() -> str:
    today_date = datetime.now().strftime("%Y-%m-%d")
    return os.path.join(LOG_DIR, f"monitor_log_{today_date}.txt")

def print_safe(msg: str):
    import sys
    try:
        print(msg)
    except UnicodeEncodeError:
        try:
            enc = sys.stdout.encoding or 'ascii'
            print(msg.encode(enc, errors='replace').decode(enc))
        except Exception:
            print(msg.encode('ascii', errors='replace').decode('ascii'))

def log_event(msg: str, level: str = "info"):
    log_file = get_log_filename()
    logger = logging.getLogger()
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
    fh = logging.FileHandler(log_file, encoding='utf-8')
    fh.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s', '%H:%M:%S'))
    logger.addHandler(fh)
    logger.setLevel(logging.INFO)
    print_safe(msg)
    if level == "error":
        logging.error(msg)
    elif level == "warning":
        logging.warning(msg)
    else:
        logging.info(msg)

# Enricher settings
ENRICHER_RATE_PER_MINUTE = get_config_val("ENRICHER", "RATE_PER_MINUTE", 45)
ENRICHER_BATCH_SIZE = get_config_val("ENRICHER", "BATCH_SIZE", 5)
ENRICHER_POLL_INTERVAL_SECS = get_config_val("ENRICHER", "POLL_INTERVAL_SECS", 10)
ENRICHER_MAX_RETRIES = get_config_val("ENRICHER", "MAX_RETRIES", 3)
ENRICHER_CONCURRENCY = get_config_val("ENRICHER", "CONCURRENCY",1)
ENRICHER_MISS_TTL_SECS = get_config_val("ENRICHER", "MISS_TTL_SECS", 300)
ENRICHER_COVER_PACING_SECS = get_config_val("ENRICHER", "COVER_PACING_SECS", 10)
