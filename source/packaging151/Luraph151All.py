"""Entry point of Luraph151.exe, the all-in-one tool (the program is app/tool151.py "all";
build: packaging151/build151.py).

Source checkout: python packaging151/Luraph151All.py FILE ..."""
import os
import runpy
import sys

KIND = "all"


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
    from app import tool151
    return tool151.main(KIND, argv)


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        import multiprocessing
        multiprocessing.freeze_support()
    sys.exit(main())
