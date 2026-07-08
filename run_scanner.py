import sys
import os
import subprocess

def main():
    env = os.environ.copy()
    if "--local" in sys.argv:
        env["DATABASE_DB_TYPE"] = "local"
        print("[*] Starting Radio Analytics Stream Scanner (local SQLite)...")
    else:
        print("[*] Starting Radio Analytics Stream Scanner...")
    try:
        subprocess.run([sys.executable, "-m", "src.radio_stream_scanner.scanner"], env=env)
    except KeyboardInterrupt:
        print("\n[-] Stream scanner stopped cleanly.")

if __name__ == "__main__":
    main()
