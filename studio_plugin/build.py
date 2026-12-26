"""Build Mastery's Studio plugin as Mastery.rbxmx.

    python build.py                 -> writes build/Mastery.rbxmx
    python build.py --install       -> also copies it to %LOCALAPPDATA%/Roblox/Plugins

The plugin is one Script (src/Main.server.lua) with the other src/*.lua files as ModuleScripts inside it, and the pieces
of the finger hands (hands/Pieces.rbxmx: hands_spec.py and hands/make.luau make them).
"""
import os
import shutil
import sys
import xml.etree.ElementTree as ElementTree
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
OUT = os.path.join(HERE, "build", "Mastery.rbxmx")

_ref = 0


def item(cls, name, source, children=""):
    global _ref
    _ref += 1
    # CDATA cannot hold "]]>": split it if a source ever has one
    body = source.replace("]]>", "]]]]><![CDATA[>")
    return (
        f'<Item class="{cls}" referent="RBX{_ref:04d}"><Properties>'
        f'<string name="Name">{escape(name)}</string>'
        f'<ProtectedString name="Source"><![CDATA[{body}]]></ProtectedString>'
        f"</Properties>{children}</Item>"
    )


def read(name):
    with open(os.path.join(SRC, name), encoding="utf-8") as f:
        return f.read()


def pieces():
    """(the folder with the pieces of the hands, the data they are made of)"""
    model = ElementTree.parse(os.path.join(HERE, "hands", "Pieces.rbxmx")).getroot()
    return [ElementTree.tostring(model.find(tag), encoding="unicode") for tag in ("Item", "SharedStrings")]


def build():
    modules = sorted(n for n in os.listdir(SRC) if n.endswith(".lua") and n != "Main.server.lua")
    kids = "".join(item("ModuleScript", n[:-4], read(n)) for n in modules)
    hands, data = pieces()
    xml = (
        '<roblox xmlns:xmime="http://www.w3.org/2005/05/xmlmime" version="4">'
        + item("Script", "Mastery", read("Main.server.lua"), kids + hands)
        + data
        + "</roblox>"
    )
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(xml)
    return OUT, modules


if __name__ == "__main__":
    path, modules = build()
    print(f"built {path} ({os.path.getsize(path)} bytes, modules: {', '.join(m[:-4] for m in modules)})")
    if "--install" in sys.argv:
        dest = os.path.join(os.environ["LOCALAPPDATA"], "Roblox", "Plugins", "Mastery.rbxmx")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(path, dest)
        old = os.path.join(os.path.dirname(dest), "RigKit.rbxmx")   # its name before: two copies would both load
        if os.path.exists(old):
            os.remove(old)
        print("installed", dest)
