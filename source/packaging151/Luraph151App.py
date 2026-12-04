"""Entry point of Luraph151-App.exe, the window of the Luraph 15.1 tool (the program is
app/server151.py + app/ui151.html over app/tool151.py; build: packaging151/build151.py).

  Luraph151-App.exe                      open the window
  Luraph151-App.exe --port N --no-window serve the page only (open http://127.0.0.1:N/ yourself)

Source checkout: python packaging151/Luraph151App.py [--port N] [--no-window]"""
import os
import runpy
import sys


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--worker"]:        # (internal) run a tool script inside this exe's Python
        script = argv[1]
        sys.argv = [script] + argv[2:]
        sys.path.insert(0, os.path.dirname(script))
        os.chdir(os.path.dirname(script))
        runpy.run_path(script, run_name="__main__")
        return 0
    if getattr(sys, "frozen", False):
        tool = os.path.join(sys._MEIPASS, "deobf")      # the tool tree packed into the exe
    else:
        tool = os.environ.get("DEOBF_SOURCE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.environ["DEOBF_TOOL"] = tool
    sys.path.insert(0, tool)
    from app import server151
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 0
    server151.serve(port, open_window="--no-window" not in argv)
    return 0


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        import multiprocessing
        multiprocessing.freeze_support()
    sys.exit(main())
