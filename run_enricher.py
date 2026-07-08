import sys
import subprocess

def main():
    print("[*] Starting Enricher...")
    try:
        subprocess.run([sys.executable, "-m", "src.radio_stream_scanner.enricher"])
    except KeyboardInterrupt:
        print("\n[-] Enricher stopped cleanly.")

if __name__ == "__main__":
    main()
