import sys
import subprocess

def main():
    if len(sys.argv) > 1 and sys.argv[1].lower() == "vercel":
        print("[*] Starting Greek Radio Analytics Web Application under Vercel CLI (vercel dev)...")
        try:
            subprocess.run("vercel dev", shell=True)
        except Exception as e:
            print(f"[-] Failed to start Vercel Dev environment: {e}")
            print("    Please ensure you have the vercel CLI installed: npm install -g vercel")
    else:
        print("[*] Starting Greek Radio Analytics Web Application in Local Development mode (SQLite)...")
        try:
            subprocess.run([sys.executable, "-m", "src.frontend.app"])
        except KeyboardInterrupt:
            print("\n[-] Web application stopped cleanly.")

if __name__ == "__main__":
    main()
