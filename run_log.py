"""
run_log.py - keeps a log of every run.py step, to find hiccups and slow downs.

data/run_logs/<time>/<nn>-<step>.log holds each step's output with a time on every line; summary.txt in the same
folder lists each step's duration and exit code, the lines that look like trouble, and pauses over SLOW seconds.

    python run_log.py            # print the latest summary
"""
import glob
import os
import re
import subprocess
import time

import config

DIR = os.path.join(config.DATA_DIR, "run_logs")
SLOW = 90                                                           # seconds with no output
TROUBLE = re.compile(r"Traceback|Error\b|\bERROR\b|\bWARNING\b|time[d ]?\s?out|✗|NOT posted|\bHELD\b|SKIPPED|"
                     r"skipping|failed: [1-9]|\b50[0-4]\b.*(error|gateway)", re.I)

ROUTINE = re.compile(r"already[- ]|posts not in it|Skipped:\s+0\b")      # normal on a repeat run


class Run:
    def __init__(self):
        self.folder = os.path.join(DIR, time.strftime("%Y%m%d-%H%M%S"))
        self.steps = 0

    def step(self, name, cmd, cwd, interactive=True):
        """Run one step, showing and saving its output. Returns the exit code."""
        os.makedirs(self.folder, exist_ok=True)
        self.steps += 1
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        start = last = time.time()
        trouble, slow, previous = [], [], "(start)"
        with open(os.path.join(self.folder, f"{self.steps:02d}-{name}.log"), "w", encoding="utf-8") as log:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=None if interactive else subprocess.DEVNULL,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1)
            for line in proc.stdout:
                now = time.time()
                if now - last > SLOW:
                    slow.append(f"{now - last:.0f}s after: {previous[:160]}")
                last, line = now, line.rstrip("\n")
                print(line, flush=True)
                log.write(f"{time.strftime('%H:%M:%S')}  {line}\n")
                log.flush()
                if line.strip():
                    previous = line.strip()
                    if TROUBLE.search(line) and " DEBUG " not in line and not ROUTINE.search(line):
                        trouble.append(previous[:220])
            code = proc.wait()
        with open(os.path.join(self.folder, "summary.txt"), "a", encoding="utf-8") as f:
            f.write(f"{self.steps:02d} {name}: {time.time() - start:.0f}s, exit {code}, "
                    f"{len(trouble)} line(s) to check, {len(slow)} slow pause(s)\n")
            for t in trouble[:40]:
                f.write(f"      ! {t}\n")
            if len(trouble) > 40:
                f.write(f"      ! ... {len(trouble) - 40} more in the step's log\n")
            for s in slow:
                f.write(f"      ~ {s}\n")
        return code


if __name__ == "__main__":
    done = sorted(glob.glob(os.path.join(DIR, "*", "summary.txt")))
    print(open(done[-1], encoding="utf-8").read() if done else "no runs logged yet")
