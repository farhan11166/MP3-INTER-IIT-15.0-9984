"""Install the pinned SEC filing tables used by the fund backtester."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


HERE = Path(__file__).resolve().parent


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(archive, missing, target, user_agent):
    with TemporaryDirectory(prefix="sec-setup-", dir=target) as workspace:
        staging = Path(workspace)
        download = staging / "download"
        url = archive["url"]
        print(f"Downloading {url}", flush=True)
        subprocess.run(
            ["curl", "--fail", "--silent", "--show-error", "--location",
             "--retry", "3", "--connect-timeout", "30", "--user-agent", user_agent,
             "--output", str(download), url],
            check=True,
        )
        if url.endswith(".zip"):
            with ZipFile(download) as zipped:
                members = {Path(name).name.casefold(): name for name in zipped.namelist()}
                for relative in missing:
                    member = members[relative.name.casefold()]
                    with zipped.open(member) as source, (staging / relative.name).open("wb") as output:
                        shutil.copyfileobj(source, output)
        else:
            relative, = missing
            download.rename(staging / relative.name)
        for relative in missing:
            if sha256(staging / relative.name) != archive["files"][relative.as_posix()]:
                raise ValueError(f"SEC download differs from the pinned snapshot: {relative}")
        for relative in missing:
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            (staging / relative.name).replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-agent", help="Your organization or name and contact email for SEC requests")
    parser.add_argument("--check", action="store_true", help="Verify the local snapshot without downloading")
    parser.add_argument("--data-dir", type=Path, default=HERE.parent / "mf_etf_data",
                        help="SEC archive directory (defaults to data/mf_etf_data)")
    args = parser.parse_args()
    if not args.check and (not args.user_agent or "@" not in args.user_agent):
        parser.error('supply --user-agent "Your Name you@example.com"')

    archives = json.loads((HERE / "sec_snapshot.json").read_text(encoding="utf-8"))["archives"]
    pending = []
    problems = []
    for archive in archives:
        missing = []
        for name, digest in archive["files"].items():
            relative = Path(name)
            path = args.data_dir / relative
            if not path.exists():
                missing.append(relative)
            elif not path.is_file() or sha256(path) != digest:
                problems.append(f"Checksum mismatch: {path}")
        if missing:
            pending.append((archive, missing))
    if args.check:
        problems.extend(f"Missing: {path}" for _, files in pending for path in files)
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1

    if pending:
        args.data_dir.mkdir(parents=True, exist_ok=True)
    for archive, missing in pending:
        try:
            install(archive, missing, args.data_dir, args.user_agent)
        except (BadZipFile, OSError, ValueError, KeyError, subprocess.CalledProcessError, RuntimeError) as error:
            print(f"{archive['url']}: {error}", file=sys.stderr)
            return 1
    print(f"Verified {sum(len(archive['files']) for archive in archives)} SEC files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
