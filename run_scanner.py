import sys
import subprocess

def main():
    print("[*] Starting Radio Analytics Stream Scanner...")
    try:
        subprocess.run([sys.executable, "-m", "src.radio_stream_scanner.scanner"])
    except KeyboardInterrupt:
        print("\n[-] Stream scanner stopped cleanly.")

if __name__ == "__main__":
    main()
