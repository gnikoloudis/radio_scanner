import sys
import subprocess

def main():
    print("[*] Starting Greek Radio Analytics Web Application...")
    try:
        subprocess.run([sys.executable, "-m", "src.frontend.app"])
    except KeyboardInterrupt:
        print("\n[-] Web application stopped cleanly.")

if __name__ == "__main__":
    main()
