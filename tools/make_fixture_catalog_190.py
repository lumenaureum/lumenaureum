import argparse
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMIT = "bd67a3c4"
FILES = ("plugin_catalog.py", "plugin_install.py", "updates.py")

def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(REPO / "tests" / "fixtures" / "catalog-1.9.0"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        data = subprocess.run(["git", "-C", str(REPO), "show", f"{COMMIT}:{name}"], check=True,
                              capture_output=True).stdout
        (out / f"{name}.txt").write_bytes(data)
        print(f"{out / name}.txt: {len(data)} bytes from {COMMIT}")

if __name__ == "__main__":
    main()

