"""Job driver: propdump.exe --list into the job folder, then install archetypes.json as map-mcp's game index.
argv: <propdump.exe> <game_dir> <job_out> <index_path>"""
import os
import shutil
import subprocess
import sys


def main() -> int:
    exe, game, out, index = sys.argv[1:5]
    rc = subprocess.call([exe, game, out, "--list"])
    src = os.path.join(out, "archetypes.json")
    if rc != 0 or not os.path.isfile(src):
        print(f"propdump --list failed (exit {rc})", flush=True)
        return rc or 1
    tmp = index + ".tmp"
    shutil.copyfile(src, tmp)
    os.replace(tmp, index)
    print(f"index installed: {index}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
