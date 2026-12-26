"""The pieces hands/make.luau cut, out of the test place they were made in: python hands_take.py place.rbxlx
-> hands/Pieces.rbxmx, a model like any other (build.py packs it into the plugin)."""
import os
import sys
import xml.etree.ElementTree as ElementTree

place = ElementTree.parse(sys.argv[1]).getroot()
folder = next(item for item in place.iter("Item") if item.get("class") == "Folder" and any(
    prop.get("name") == "Name" and prop.text == "Pieces" for prop in item.find("Properties")))
used = {prop.text.strip() for kind in ("SharedString", "NetAssetRef") for prop in folder.iter(kind) if prop.text}   # (a solid's shape is under the second)
out = ElementTree.Element("roblox", version="4")
out.append(folder)
kept = ElementTree.SubElement(out, "SharedStrings")
kept.extend(entry for entry in place.find("SharedStrings") if entry.get("md5") in used)
for number, item in enumerate(folder.iter("Item")):
    item.set("referent", "HAND%d" % number)
target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hands", "Pieces.rbxmx")
ElementTree.ElementTree(out).write(target, encoding="utf-8")
assert used <= {entry.get("md5") for entry in kept}, "a piece's data is missing"
print(len(folder.findall("Item")), "pieces", os.path.getsize(target), "bytes")
