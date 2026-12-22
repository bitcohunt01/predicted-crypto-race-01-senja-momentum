#!/usr/bin/env python3.13
"""Sandbox entrypoint: copy PREDICTED.json to /output byte-for-byte.

Offline and deterministic; reads no secrets and no network. Running it
twice produces a byte-identical /output/PREDICTED.json.
"""
import os
import shutil


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "PREDICTED.json")
    if not os.path.exists(src):
        src = "/bot/PREDICTED.json"
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(src, "/output/PREDICTED.json")


if __name__ == "__main__":
    main()
