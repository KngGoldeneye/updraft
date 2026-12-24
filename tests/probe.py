import subprocess, os, time, sys, webbrowser
sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
sys.path.insert(0, '.')
from updraft import windows as w
from pathlib import Path
exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
env = {k: v for k, v in os.environ.items() if k.lower() != "psmodulepath"}
for tag, cmd in (("com", w.LIST_PROGRAMS), ("startapps", "Get-StartApps | Select -First 5 | Out-String"), ("count", "(New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder').Items().Count")):
    for e in (env, None):
        t = time.time()
        try:
            r = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, encoding="utf-8", errors="replace", timeout=60, env=e, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            print(tag, e is None, r.returncode, round(time.time()-t, 1), repr(r.stdout[:600]), repr(r.stderr[:500]))
        except Exception as x: print(tag, repr(x))
for root in (os.environ["ProgramData"], os.environ["APPDATA"]):
    print([p.stem for p in (Path(root) / "Microsoft/Windows/Start Menu/Programs").rglob("*.lnk")][:60])
print(webbrowser.open("https://example.com"), webbrowser.get())
for i in range(12):
    time.sleep(1.5); print(i, w.front()[1:2], [t for _, t in w.windows() if t])
