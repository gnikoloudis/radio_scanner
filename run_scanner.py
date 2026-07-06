import sys
import os
import subprocess

def main():
    env = os.environ.copy()
    if len(sys.argv) > 1 and sys.argv[1].lower() in ["hetzner", "vercel"]:
        print("[*] Starting Radio Analytics Stream Scanner in Production Database mode (Supabase)...")
        env["DATABASE_DB_TYPE"] = "supabase"
    else:
        print("[*] Starting Radio Analytics Stream Scanner in Local Development mode (SQLite)...")
    
    try:
        subprocess.run([sys.executable, "-m", "src.radio_stream_scanner.scanner"], env=env)
    except KeyboardInterrupt:
        print("\n[-] Stream scanner stopped cleanly.")

if __name__ == "__main__":
    main()
