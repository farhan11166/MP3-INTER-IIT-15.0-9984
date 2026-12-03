"""Install the shared fund snapshot from a publicly readable Drive folder."""

import argparse
import importlib.metadata
import subprocess
import sys
from pathlib import Path

URL = "https://drive.google.com/drive/folders/1RkFibaCs5ZnLWlq159zi9_BRJReNkdix"
DEST = Path(__file__).resolve().parents[1] / "mf_etf_data"
MARKER = Path("series_class/company_tickers_mf.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="Check public access without downloading data")
    parser.add_argument("--smoke-test", action="store_true", help="Download and parse only the fund directory in a temporary folder")
    args = parser.parse_args()
    try:
        try:
            installed = importlib.metadata.version("gdown")
        except importlib.metadata.PackageNotFoundError:
            installed = None
        if installed != "6.0.0":
            subprocess.run([sys.executable, "-m", "pip", "install", "gdown==6.0.0"], check=True)
        import gdown

        print("Listing the public Drive folder. This can take several minutes.", flush=True)
        listing = gdown.download_folder(url=URL, use_cookies=False, skip_download=True, quiet=True)
        files = [(Path(entry.path), f"https://drive.google.com/uc?id={entry.id}") for entry in listing]
        paths = {path for path, _ in files}
        prefix = Path() if MARKER in paths else Path("mf_etf_data")
        if prefix / MARKER not in paths:
            raise ValueError("The public folder listing is missing the fund share-class directory.")
        files = [(path.relative_to(prefix), url) for path, url in files if path.is_relative_to(prefix)]
        print(f"Public folder lists {len(files)} fund files. Destination: {DEST}", flush=True)
        if args.list:
            return 0

        if args.smoke_test:
            import json
            from tempfile import TemporaryDirectory

            url = dict(files)[MARKER]
            with TemporaryDirectory() as directory:
                output = Path(directory) / MARKER.name
                gdown.download(url=url, output=str(output), use_cookies=False)
                with output.open(encoding="utf-8-sig") as stream:
                    json.load(stream)
                print(f"Signed-out test passed: downloaded and parsed {output.stat().st_size:,} bytes.")
            return 0

        for path, url in files:
            output = (DEST / path).resolve()
            if not output.is_relative_to(DEST.resolve()):
                raise ValueError(f"Unsafe path in Drive listing: {path}")
            output.parent.mkdir(parents=True, exist_ok=True)
            if gdown.download(url=url, output=str(output), use_cookies=False, resume=True) is None:
                raise ValueError(f"Could not download {path}. Check sharing or Drive download limits and retry.")
        print(f"Fund data ready at {DEST}")
        return 0
    except subprocess.CalledProcessError as error:
        print(error.stderr or str(error), file=sys.stderr)
        print("If Drive denied access, the folder and files must be downloadable by anyone with the link.",
              file=sys.stderr)
    except (OSError, ValueError, KeyError) as error:
        print(error, file=sys.stderr)
    except Exception as error:
        print(f"Drive download failed: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command to resume.", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
