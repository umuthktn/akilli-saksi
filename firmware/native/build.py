"""Build the firmware core as a shared library for the PC test bench.

Works on Windows, macOS and Linux:
  - g++ or clang++ (Linux, macOS; MSYS2 / MinGW-w64 / w64devkit on Windows)
  - cl.exe (Visual Studio, run from a "Developer PowerShell / Command Prompt")

On Windows the MSYS2 compilers in C:\\msys64 are used first, whatever the PATH says, and a
compiler that makes 32-bit files is skipped when Python is 64-bit (it would give WinError 193).

Usage:  python firmware/native/build.py      (or: python run.py build)
"""
import os
import shutil
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.normpath(os.path.join(HERE, "..", "src", "core"))
APP = os.path.normpath(os.path.join(HERE, "..", "src", "app"))
SRC = [os.path.join(CORE, "controller.cpp"), os.path.join(APP, "device_app.cpp"),
       os.path.join(HERE, "c_api.cpp"), os.path.join(HERE, "app_api.cpp")]
INC = [CORE, APP]
OUT = os.path.join(HERE, {"win32": "saksi.dll", "darwin": "libsaksi.dylib"}.get(sys.platform, "libsaksi.so"))
PY64 = struct.calcsize("P") == 8

WIN_GXX = [r"C:\msys64\ucrt64\bin\g++.exe", r"C:\msys64\mingw64\bin\g++.exe",
           r"C:\msys64\clang64\bin\clang++.exe", r"C:\w64devkit\bin\g++.exe"]

HELP = ("No suitable C++ compiler found.\n"
        "  Windows: install MSYS2 (msys2.org), open 'MSYS2 UCRT64' and run\n"
        "           pacman -S mingw-w64-ucrt-x86_64-gcc      (then run this again)\n"
        "  macOS:   xcode-select --install\n"
        "  Linux:   sudo apt install g++")


def _env_for(exe):
    """PATH with the compiler's own folder first, so it finds its helper programs and DLLs."""
    env = dict(os.environ)
    env["PATH"] = os.path.dirname(exe) + os.pathsep + env.get("PATH", "")
    return env


def _target(exe):
    try:
        return subprocess.run([exe, "-dumpmachine"], capture_output=True, text=True,
                              env=_env_for(exe), timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def find_gxx():
    cands = []
    if sys.platform == "win32":
        cands += [c for c in WIN_GXX if os.path.exists(c)]
    cands += [c for c in (shutil.which("g++"), shutil.which("clang++")) if c]
    for exe in cands:
        tgt = _target(exe)
        if not tgt:
            continue
        if sys.platform == "win32" and PY64 and not tgt.startswith(("x86_64", "aarch64")):
            print("Skipping %s: it builds 32-bit files (%s) but this Python is 64-bit." % (exe, tgt))
            continue
        return exe, tgt
    return None, None


def build():
    gxx, tgt = find_gxx()
    if gxx:
        cmd = [gxx, "-std=c++11", "-O2", "-Wall", "-Wextra", "-shared"] + ["-I" + d for d in INC] + SRC + ["-o", OUT]
        if sys.platform == "win32":
            # static runtime: the DLL then loads without the compiler's DLLs on PATH
            cmd += ["-static", "-static-libgcc", "-static-libstdc++"]
        elif sys.platform == "darwin":
            cmd += ["-fPIC", "-dynamiclib"]
        else:
            cmd += ["-fPIC"]
        env = _env_for(gxx)
        print("Compiler: %s (%s)" % (gxx, tgt))
    elif sys.platform == "win32" and shutil.which("cl"):
        cmd = ["cl", "/nologo", "/O2", "/EHsc", "/LD"] + ["/I" + d for d in INC] + SRC + ["/Fe:" + OUT, "/Fo:" + HERE + os.sep]
        env = None
    else:
        sys.exit(HELP)
    if os.path.exists(OUT):
        try:
            os.remove(OUT)
        except OSError:
            sys.exit("Cannot replace %s: close any Python window that is using it and try again." % OUT)
    subprocess.run(cmd, check=True, cwd=HERE, env=env)
    print("built", OUT)
    sync_wokwi()


def sync_wokwi():
    """The Wokwi project needs the shared code next to sketch.ino: copy it, so there is one source."""
    dst = os.path.normpath(os.path.join(HERE, "..", "..", "wokwi"))
    for src in (os.path.join(CORE, "controller.h"), os.path.join(CORE, "controller.cpp"),
                os.path.join(APP, "device_app.h"), os.path.join(APP, "device_app.cpp")):
        shutil.copyfile(src, os.path.join(dst, os.path.basename(src)))


if __name__ == "__main__":
    build()
