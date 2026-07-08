import sys
import os
import subprocess

def main():
    env = os.environ.copy()
    if "--local" in sys.argv:
        env["DATABASE_DB_TYPE"] = "local"
        print("[*] Starting Enricher (local SQLite)...")
    else:
        print("[*] Starting Enricher...")
    try:
        subprocess.run([sys.executable, "-m", "src.radio_stream_scanner.enricher"], env=env)
    except KeyboardInterrupt:
        print("\n[-] Enricher stopped cleanly.")

if __name__ == "__main__":
    main()
