import sys
import os
import subprocess

def main():
    env = os.environ.copy()
    if "--local" in sys.argv:
        env["DATABASE_DB_TYPE"] = "local"
        print("[*] Starting Greek Radio Analytics Web Application (local SQLite)...")
    else:
        print("[*] Starting Greek Radio Analytics Web Application...")
    try:
        subprocess.run([sys.executable, "-m", "src.frontend.app"], env=env)
    except KeyboardInterrupt:
        print("\n[-] Web application stopped cleanly.")

if __name__ == "__main__":
    main()
