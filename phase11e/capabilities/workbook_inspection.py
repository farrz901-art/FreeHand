"""Read-only OOXML workbook diagnostics. Makes no claim about engineering validity."""

from __future__ import annotations

import json
import posixpath
import sys
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


XML_LIMIT = 32 * 1024 * 1024
WITNESS_LIMIT = 24


def local(tag):
    return tag.rsplit("}", 1)[-1]


def find_child(element, tag):
    return next((child for child in element if local(child.tag) == tag), None)


def worksheet_report(root):
    if local(root.tag) != "worksheet":
        raise ValueError("Workbook relation did not lead to a worksheet")
    sheet_data = find_child(root, "sheetData")
    counts = {"cells": 0, "formulas": 0, "uncached_formulas": 0, "error_cells": 0}
    errors = []
    uncached = []
    for row in () if sheet_data is None else sheet_data:
        for cell in row:
            if local(cell.tag) != "c":
                continue
            counts["cells"] += 1
            address = cell.get("r")
            value = find_child(cell, "v")
            if find_child(cell, "f") is not None:
                counts["formulas"] += 1
                if value is None or not value.text:
                    counts["uncached_formulas"] += 1
                    if len(uncached) < WITNESS_LIMIT:
                        uncached.append(address)
            if cell.get("t") == "e":
                counts["error_cells"] += 1
                if len(errors) < WITNESS_LIMIT:
                    errors.append({"cell": address, "error": None if value is None else value.text})
    return dict(counts, uncached_examples=uncached, error_examples=errors)


def target_path(relation):
    target = urlsplit(relation.get("Target", ""))
    if (relation.get("TargetMode") == "External" or target.scheme or target.netloc
            or target.query or target.fragment or not target.path):
        raise ValueError("Invalid or external worksheet relationship")
    path = posixpath.normpath(target.path.lstrip("/") if target.path.startswith("/")
                              else posixpath.join("xl", target.path))
    if not path.startswith("xl/"):
        raise ValueError("Worksheet target escapes the workbook directory")
    return path


def inspect_workbook(source):
    remaining = XML_LIMIT
    with ZipFile(source) as package:
        names = package.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Workbook package has duplicate members")

        def read_xml(name):
            nonlocal remaining
            size = package.getinfo(name).file_size
            if size > remaining:
                raise ValueError("Workbook XML exceeds the 32 MiB inspection budget")
            remaining -= size
            data = package.read(name).decode("utf-8-sig")
            if "<!DOCTYPE" in data.upper() or "<!ENTITY" in data.upper():
                raise ValueError("Workbook XML contains an unsupported DTD")
            return ET.fromstring(data)

        workbook = read_xml("xl/workbook.xml")
        sheets_element = find_child(workbook, "sheets")
        if sheets_element is None:
            raise ValueError("Workbook has no sheet directory")
        relationships = {item.get("Id"): item for item in read_xml("xl/_rels/workbook.xml.rels")}
        sheets = []
        for sheet in sheets_element:
            relation_id = next((value for key, value in sheet.attrib.items() if local(key) == "id"), None)
            relation = relationships.get(relation_id)
            if relation is None:
                raise ValueError("Workbook sheet has no matching relationship")
            kind = relation.get("Type", "").rsplit("/", 1)[-1]
            entry = {"name": sheet.get("name"), "state": sheet.get("state", "visible"), "kind": kind}
            if kind == "worksheet":
                entry.update(worksheet_report(read_xml(target_path(relation))))
            sheets.append(entry)

    totals = {key: sum(sheet.get(key, 0) for sheet in sheets)
              for key in ("cells", "formulas", "uncached_formulas", "error_cells")}
    return {
        "scope": "workbook-structure",
        "status": "errors_recorded" if totals["error_cells"] else "inspected",
        "metric_status": "unknown",  # Structure alone makes no engineering assertion.
        "totals": totals, "sheets": sheets,
    }


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: workbook_inspection.py PATH.xlsx")
    try:
        print(json.dumps(inspect_workbook(sys.argv[1]), ensure_ascii=False))
    except (OSError, KeyError, ValueError, ET.ParseError, BadZipFile) as exc:
        print(json.dumps({"scope": "workbook-structure", "status": "unreadable", "reason": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
