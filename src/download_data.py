"""Download the Kaggle training dataset into data/hospital_deterioration/ and verify its checksums.

    python -m src.download_data            # Kaggle API if credentials are set, otherwise the author's GitHub mirror
    python -m src.download_data --mirror   # skip Kaggle and use the mirror directly

Dataset: Kaggle ``tarekmasryo/hospital-deterioration-dataset`` (CC BY 4.0, fully simulated). The author publishes the
same files with SHA-256 checksums at https://github.com/tarekmasryo/hospital-deterioration-dataset; every file is
checked against those pinned hashes, so you know you trained on exactly the published data.

Credentials are never stored in code. For the Kaggle route put KAGGLE_USERNAME and KAGGLE_KEY in the git-ignored
``.env`` (see .env.example) or use ``~/.kaggle/kaggle.json`` outside the repository.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
from pathlib import Path

from src.data_loader import DATASET_DIR, FILES, KAGGLE_SLUG, KAGGLE_URL, ROOT, SHA256, find_dataset, sha256

MIRROR_RAW = "https://raw.githubusercontent.com/tarekmasryo/hospital-deterioration-dataset/main"
EXTRA = ("LICENSE", "data_dictionary.md")          # licence + column dictionary, kept next to the data


def _via_kaggle() -> bool:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi
        api = KaggleApi()
        api.authenticate()
    except Exception as exc:                       # package missing or no/invalid credentials
        print(f"Kaggle API unavailable ({exc.__class__.__name__}: {exc}) — falling back to the author's mirror.")
        return False
    tmp = DATASET_DIR / "_kaggle"
    tmp.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {KAGGLE_SLUG} from Kaggle …")
    api.dataset_download_files(KAGGLE_SLUG, path=str(tmp), unzip=True)
    found = find_dataset(tmp)
    if found is None:
        print("Kaggle download did not contain the expected files.")
        return False
    for f in FILES:
        shutil.move(str(found / f), DATASET_DIR / f)
    shutil.rmtree(tmp, ignore_errors=True)
    return True


def _via_mirror() -> None:
    for name, sub in [(f, f"data/{f}") for f in FILES] + [(f, f) for f in EXTRA]:
        dest = DATASET_DIR / name
        print(f"  {sub} …", end=" ", flush=True)
        with urllib.request.urlopen(f"{MIRROR_RAW}/{sub}", timeout=120) as r, open(dest, "wb") as out:
            shutil.copyfileobj(r, out)
        print(f"{dest.stat().st_size / 1e6:.1f} MB")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mirror", action="store_true", help="skip the Kaggle API")
    args = ap.parse_args()
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    if args.mirror or not _via_kaggle():
        print(f"Downloading from the author's mirror ({MIRROR_RAW.split('/main')[0]}) …")
        try:
            _via_mirror()
        except Exception as exc:
            print(f"Download failed: {exc}\nManual route: open {KAGGLE_URL}, click Download, unzip, and put "
                  f"{' and '.join(FILES)} into {DATASET_DIR}")
            return 1
    ok = True
    for f in FILES:
        got = sha256(DATASET_DIR / f)
        match = got == SHA256[f]
        ok &= match
        print(f"  sha256 {f}: {'OK' if match else 'MISMATCH (a newer dataset version?) ' + got}")
    print(f"Saved to {DATASET_DIR.relative_to(ROOT)} (git-ignored). Next:  python -m src.train")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
