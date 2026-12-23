"""Does a server outlive its terminal or client? One line per scenario."""
import json, os, pty, shutil, signal, subprocess, sys, tempfile, threading, time

BIN = os.environ["SERVER_BIN"]
TMP = tempfile.mkdtemp()
CFG = os.path.join(TMP, "c.toml"); open(CFG, "w").write("log_level = 0\n")
HTTPCFG = os.path.join(TMP, "h.toml"); open(HTTPCFG, "w").write('port = "18080"\n')
WAIT = 12
INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "p", "version": "1"}}}) + "\n"

def pids(tag):
    out = subprocess.run(["ps", "-A", "-o", "pid=,stat=,command="], capture_output=True, text=True).stdout
    return [int(l.split()[0]) for l in out.splitlines() if l.split(None, 2)[2:] and l.split(None, 2)[2].startswith(tag) and not l.split()[1].startswith("Z")]

def fate(name, tag, act):
    """Runs act() and says when every process whose command has tag is gone."""
    if not pids(tag):
        print(f"RESULT {name}: SETUP FAILED, no process", flush=True); return
    t = time.time(); act()
    while time.time() - t < WAIT:
        if not pids(tag):
            print(f"RESULT {name}: ended after {time.time()-t:.1f}s", flush=True); return
        time.sleep(0.1)
    left = pids(tag)
    print(f"RESULT {name}: STILL ALIVE after {WAIT}s", flush=True)
    for p in left:
        try: os.kill(p, signal.SIGKILL)
        except ProcessLookupError: pass

def copy(tag):
    p = os.path.join(TMP, "srv-" + tag); shutil.copy(BIN, p); os.chmod(p, 0o755); return p

def in_terminal(argv):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(argv[0], argv)
    def drain():
        try:
            while os.read(fd, 65536): pass
        except OSError: pass
    # On macOS closing the master while another thread reads it can block, so
    # poll with a non-blocking descriptor.
    os.set_blocking(fd, False)
    stop = threading.Event()
    def loop():
        while not stop.is_set():
            try: os.read(fd, 65536)
            except BlockingIOError: time.sleep(0.05)
            except OSError: return
    th = threading.Thread(target=loop, daemon=True); th.start()
    time.sleep(4)
    def close():
        stop.set(); th.join(1); os.close(fd)
        threading.Thread(target=lambda: os.waitpid(pid, 0), daemon=True).start()
    return close

CLIENT = r'''
import subprocess, sys, signal, time, os
if sys.argv[1] == "survive": signal.signal(signal.SIGHUP, signal.SIG_IGN)
p = subprocess.Popen(sys.argv[2:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(os.environ["ERRLOG"], "wb"))
if sys.argv[1].startswith("leak"):  # a detached helper that inherited the write end
    os.set_inheritable(p.stdin.fileno(), True)
    if sys.argv[1] == "leakboth": os.set_inheritable(p.stdout.fileno(), True)
    subprocess.Popen(["sleep", "40"], close_fds=False, start_new_session=True)
p.stdin.write(open(os.environ["INIT"], "rb").read()); p.stdin.flush(); p.stdout.readline()
time.sleep(60)
'''
os.environ["INIT"] = os.path.join(TMP, "init"); open(os.environ["INIT"], "w").write(INIT)
cl = os.path.join(TMP, "client.py"); open(cl, "w").write(CLIENT)

w = os.path.join(TMP, "npm"); osn = "darwin" if sys.platform == "darwin" else "linux"
arch = "arm64" if os.uname().machine in ("arm64", "aarch64") else "amd64"
n = f"kubernetes-mcp-server-{osn}-{arch}"
d = os.path.join(w, "node_modules", n, "bin"); os.makedirs(d); shutil.copy(BIN, os.path.join(d, n))
shutil.copy(os.path.join(os.environ["REPO"], "npm/kubernetes-mcp-server/bin/index.js"), os.path.join(w, "index.js"))
def show(when):
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,stat=,command="], capture_output=True, text=True).stdout
    for l in out.splitlines():
        if "kubernetes-mcp-server-" in l or "index.js" in l: print("PS", when, l[:200], flush=True)
for i in range(3):
    close = in_terminal(["node", os.path.join(w, "index.js")])
    show("before"); close(); time.sleep(5); show("after 5s"); time.sleep(5); show("after 10s")
    for q in pids("node " + w) + pids(os.path.realpath(w)) + pids(w): os.kill(q, signal.SIGKILL)
    print("RESULT round", i, "done", flush=True); time.sleep(1)
