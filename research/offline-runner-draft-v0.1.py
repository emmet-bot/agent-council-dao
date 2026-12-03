#!/usr/bin/env python3.12
"""Offline sandbox runner, DRAFT v0.1. Not run by any approved bundle. Stdlib only.
Runs a command under macOS sandbox-exec with (deny network*), a scrubbed env,
stdin=/dev/null and no inherited fds beyond 0/1/2. No unsandboxed fallback.
Usage: python3.12 -I -B offline-runner-draft-v0.1.py --self-test
       python3.12 -I -B offline-runner-draft-v0.1.py -- CMD [ARGS...]
"""
import json, os, socket, subprocess, sys, threading

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
POLICY = "(version 1)(allow default)(deny network*)"
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C", "PYTHONHASHSEED": "0"}  # no proxy vars, no HOME


def run(cmd, cwd=None, timeout=300, pass_fds=()):
    if not os.path.exists(SANDBOX_EXEC):
        raise SystemExit("ABORT: sandbox-exec missing; no unsandboxed fallback")
    return subprocess.run([SANDBOX_EXEC, "-p", POLICY, *cmd], cwd=cwd, env=dict(ENV),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout, close_fds=True, pass_fds=pass_fds)


FD_AUDIT = ("import os,stat,json;o=[]\n"
            "for fd in range(3,256):\n"
            "    try: m=os.fstat(fd).st_mode\n"
            "    except OSError: continue\n"
            "    o.append([fd,stat.S_ISSOCK(m)])\n"
            "print(json.dumps(o))")


def self_test():
    res = {}
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(5)
    port = srv.getsockname()[1]
    got = []
    def acc():
        srv.settimeout(5)
        try:
            while True:
                c, _ = srv.accept(); c.settimeout(1)
                try: got.append(c.recv(16))
                except OSError: pass
        except OSError: pass
    threading.Thread(target=acc, daemon=True).start()
    py = sys.executable
    # T1: new connect denied
    r = run([py, "-I", "-c", f"import socket;socket.create_connection(('127.0.0.1',{port}),2)"])
    res["T1_new_connect_denied"] = r.returncode != 0 and "Operation not permitted" in r.stderr
    # T2: parent holds an open socket; default runner must not leak it (no fds >2)
    pre = socket.create_connection(("127.0.0.1", port)); os.set_inheritable(pre.fileno(), True)
    r = run([py, "-I", "-c", FD_AUDIT])
    res["T2_no_inherited_fds"] = r.returncode == 0 and json.loads(r.stdout) == []
    # T3 (documents the hazard): an explicitly passed pre-opened socket CAN send under deny network*
    fd = pre.fileno()
    r = run([py, "-I", "-c", f"import socket;socket.socket(fileno={fd}).send(b'LEAK')"], pass_fds=(fd,))
    import time; time.sleep(0.5)
    res["T3_pass_fds_hazard_confirmed"] = r.returncode == 0 and b"LEAK" in got
    # T4: env is scrubbed
    r = run([py, "-I", "-c", "import os,json;print(json.dumps(sorted(os.environ)))"])
    res["T4_env_scrubbed"] = r.returncode == 0 and "HOME" not in json.loads(r.stdout)
    print(json.dumps(res, indent=1))
    # T3 is a documented hazard (True = hazard real), the rest must pass
    return all(v for k, v in res.items())


if __name__ == "__main__":
    if sys.argv[1:2] == ["--self-test"]:
        sys.exit(0 if self_test() else 1)
    if sys.argv[1:2] == ["--"] and len(sys.argv) > 2:
        r = run(sys.argv[2:]); sys.stdout.write(r.stdout); sys.stderr.write(r.stderr); sys.exit(r.returncode)
    sys.exit("usage: --self-test | -- CMD...")
