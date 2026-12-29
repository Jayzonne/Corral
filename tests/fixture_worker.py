"""A background tool whose child tries to detach and keeps a CPU core busy."""
import subprocess
import sys
import time

if len(sys.argv) > 1:
    end = time.time() + 300
    while time.time() < end:
        sum(range(10000))
else:
    print("ready", flush=True)
    subprocess.Popen([sys.executable, __file__, "child"], creationflags=0x8)  # DETACHED_PROCESS
    time.sleep(300)
