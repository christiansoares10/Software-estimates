"""Scripted takeoff for the FICTIONAL sample drawings. Used by the demo
walkthrough and the acceptance test. Items are tagged source='scripted_demo'
so they are never mistaken for an estimator's own measurements."""
FT = 9.0
NS_WIN_FT = [(5, 3), (16, 3), (27, 3), (38, 3), (49, 3), (5, 13), (16, 13), (27, 13), (38, 13), (49, 13)]
EW_WIN_FT = [(5, 1), (17.5, 1), (30, 1), (10, 11), (25, 11)]
SIDING = {"assembly_code": "SID-VINYL", "material": "Vinyl lap siding FIN-1 (A-601; Section 07 46 33)", "waste_pct": "0.10"}
TRIM = {"assembly_code": "TRIM-PVC", "material": "Cellular PVC trim TR-1 (A-601)", "category": "trim", "measure_type": "linear",
        "waste_pct": "0.05"}


def rect(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def calibrations(a201, a202):
    return [(a201, {"p1": [100, 320], "p2": [640, 320], "real_length_ft": 60, "name": "Elevations 1/8\""}),
            (a202, {"p1": [100, 320], "p2": [460, 320], "real_length_ft": 40, "name": "Elevations 1/8\""})]


def walls(a201, a202):
    """(key, payload) for each siding wall."""
    return [
        ("N", {"page_id": a201, "elevation": "North", "label": "North wall", "geometry": rect(100, 120, 540, 180)}),
        ("S", {"page_id": a201, "elevation": "South", "label": "South wall", "geometry": rect(100, 440, 540, 180)}),
        ("E", {"page_id": a202, "elevation": "East", "label": "East wall", "geometry": rect(100, 120, 360, 180)}),
        ("W", {"page_id": a202, "elevation": "West", "label": "West wall", "geometry": rect(100, 440, 360, 180)}),
    ]


def openings(key, page, parent_id):
    ox, oy = (100, 120) if key in ("N", "E") else (100, 440)
    wins, w, h = (NS_WIN_FT, 5, 6) if key in ("N", "S") else (EW_WIN_FT, 5, 8)
    return [{"page_id": page, "category": "opening", "measure_type": "area", "deduct": True, "parent_id": parent_id,
             "label": f"{key} window {i + 1}", "geometry": rect(ox + wx * FT, oy + wy * FT, w * FT, h * FT)}
            for i, (wx, wy) in enumerate(wins)]


def trims(a201, a202):
    return [
        {"page_id": a201, "label": "Corner NW", "dedupe_key": "corner:NW", "geometry": [[100, 120], [100, 300]]},
        {"page_id": a201, "label": "Corner NE", "dedupe_key": "corner:NE", "geometry": [[640, 120], [640, 300]]},
        {"page_id": a201, "label": "Corner SE", "dedupe_key": "corner:SE", "geometry": [[100, 440], [100, 620]]},
        {"page_id": a201, "label": "Corner SW", "dedupe_key": "corner:SW", "geometry": [[640, 440], [640, 620]]},
        {"page_id": a201, "label": "Frieze North", "dedupe_key": "frieze:N", "geometry": [[100, 120], [640, 120]]},
        {"page_id": a201, "label": "Frieze South", "dedupe_key": "frieze:S", "geometry": [[100, 440], [640, 440]]},
        {"page_id": a202, "label": "Band East", "dedupe_key": "band:E", "geometry": [[100, 210], [460, 210]]},
    ]


def run(api, project_id, a201, a202):
    """api(method, path, json) -> response json. Returns created item ids by label."""
    ids = {}
    for page, body in calibrations(a201, a202):
        api("POST", f"/api/pages/{page}/calibrations", body)
    for key, w in walls(a201, a202):
        it = api("POST", f"/api/projects/{project_id}/takeoff",
                 {**w, **SIDING, "category": "siding", "measure_type": "area", "building": "B", "source": "scripted_demo"})
        ids[w["label"]] = it["id"]
        for o in openings(key, w["page_id"], it["id"]):
            o2 = api("POST", f"/api/projects/{project_id}/takeoff", {**o, "building": "B", "elevation": w["elevation"], "source": "scripted_demo"})
            ids[o["label"]] = o2["id"]
    for t in trims(a201, a202):
        it = api("POST", f"/api/projects/{project_id}/takeoff", {**t, **TRIM, "building": "B", "source": "scripted_demo"})
        ids[t["label"]] = it["id"]
    return ids
