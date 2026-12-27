"""Sandbox entrypoint: copy the bind receipt to /output/PREDICTED.json.

Runs offline in the grader sandbox; the live bot is bot.py on the
entrant's own infrastructure.  Byte-identical output on every run.
"""
import os
import shutil


def main():
    src = "/bot/PREDICTED.json"
    if not os.path.exists(src):
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "PREDICTED.json")
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(src, "/output/PREDICTED.json")


if __name__ == "__main__":
    main()
