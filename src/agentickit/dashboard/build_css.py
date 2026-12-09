#!/usr/bin/env python3
"""Rebuild dashboard/tailwind.css from index.html (run after editing class names).

Tailwind is vendored as a static build so the dashboard works offline and never loads a CDN.
Needs node + npx. Usage:  python src/agentickit/dashboard/build_css.py
"""
import os, pathlib, shutil, subprocess, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
tmp = pathlib.Path(tempfile.mkdtemp(prefix="af-tw-"))
try:
    (tmp / "package.json").write_text('{"name":"af-tw","private":true}')
    subprocess.run(["npm", "i", "-D", "tailwindcss@3.4.17", "--silent"], cwd=tmp, check=True, shell=os.name == "nt")
    (tmp / "in.css").write_text("@tailwind base;\n@tailwind components;\n@tailwind utilities;\n")
    exe = tmp / "node_modules" / ".bin" / ("tailwindcss.cmd" if os.name == "nt" else "tailwindcss")   # the pinned v3 just installed, never npx's latest
    subprocess.run([str(exe), "-c", str(HERE / "tailwind.config.js"), "-i", str(tmp / "in.css"),
                    "-o", str(HERE / "tailwind.css"), "--minify"], cwd=HERE, check=True, shell=os.name == "nt")
    print("wrote", HERE / "tailwind.css", (HERE / "tailwind.css").stat().st_size, "bytes")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
