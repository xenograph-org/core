#!/usr/bin/env python3
"""Write the INVENTED ghost test records for the split trial into tests/split/ghosts-data/.

Every record here is invented test data: nothing in it happened, no source exists, every ID contains
`test-ghost`, every title starts with "[INVENTED TEST DATA]". They exist only to test a second topic
(docs/PLAN_split_repositories.md) and must never be copied into data/.
"""
import os

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "ghosts-data")
T = "[INVENTED TEST DATA] "
META = {"created": "2026-12-26", "created_by": "split trial (invented test data)"}
NOTE = "Invented test record for the split trial. Nothing here happened and no source exists."
UFO_DOC = "doc-atlantaconstitution-1948-07-25-chiles-whitted"     # a real ufo-topic record: the cross-topic link under test


def vo(value, as_written, precision="day"):
    return {"as_written": as_written, "value": value, "precision": precision, "status": "known",
            "origin": "manual", "note": NOTE}


def doc(i, year, title):
    return ("documents", year, {
        "id": f"doc-test-ghost-{i}", "record_type": "document", "title": T + title, "title_status": "descriptive",
        "kind": "other", "summary": NOTE, "availability": {"status": "sought", "checked_by": "split trial", "checked_on": "2026-12-26", "access": "unknown", "notes": NOTE},
        "date": vo(f"{year}-01-01", f"{year}", "year"), "record_meta": META})


def report(i, date, place, summary, docid):
    return ("reports", "document/" + date[:4], {
        "id": f"rpt-test-ghost-{i}", "record_type": "report", "source": "document",
        "source_ref": {"document": docid, "pages": "invented"}, "category": "surface",
        "observed": {"start": vo(date, date)},
        "location": {"as_written": place, "precision": "city", "status": "known", "origin": "manual", "note": NOTE},
        "witnesses": {"count": {"value": 1, "status": "known", "origin": "manual"}, "kind": ["not_stated"]}, "summary": T + summary,
        "privacy": {"names_removed": True}, "record_meta": META})


def event(i, start, title, members, stub=False):
    e = {"id": f"evt-test-ghost-{i}", "record_type": "event", "event_kind": "encounter", "title": T + title,
         "category": "apparitions", "region": "Testshire, England, UK",
         "period": {"start": start, "end": start}, "description": NOTE + " " + title + ".", "members": members,
         "timeline": [], "conflicts": [], "open_questions": [], "record_meta": META}
    if stub:
        e["record_status"] = "stub"
        e["referenced_by"] = ["doc-test-ghost-1"]
    return ("events", start[:4], e)


RECORDS = [
    doc(1, "1952", "Parish newsletter about a figure on a staircase"),
    doc(2, "1987", "Local radio phone-in about a cold room"),
    ("people", None, {"id": "witness:test-ghost-caretaker", "record_type": "person", "public": False,
                      "basis": "invented test data", "label": "A caretaker (invented test person)", "role": "Caretaker (invented)", "record_meta": META}),
    report(1, "1952-11-03", "Testshire Hall, Testshire", "A pale figure was reported on the main staircase, then not seen.",
           "doc-test-ghost-1"),
    report(2, "1952-11-09", "Testshire Hall, Testshire", "Footsteps were reported in an empty gallery.", "doc-test-ghost-1"),
    report(3, "1987-02-14", "Old Mill, Testshire", "A cold area in one room was reported by a visitor.", "doc-test-ghost-2"),
    event(1, "1952-11-03", "Figure on the staircase at Testshire Hall, November 1952",
          {"reports": ["rpt-test-ghost-1", "rpt-test-ghost-2"], "documents": ["doc-test-ghost-1", UFO_DOC],
           "people": ["witness:test-ghost-caretaker"], "analyses": ["ana-test-ghost-1", "ana-test-ghost-2"]}),
    event(2, "1987-02-14", "Cold room at the Old Mill, February 1987",
          {"reports": ["rpt-test-ghost-3"], "documents": ["doc-test-ghost-2"]}),
    event(3, "1960-01-01", "Lights in the Testshire churchyard, 1960 (short entry)", {"documents": ["doc-test-ghost-1"]},
          stub=True),
    ("analyses", "1953", {
        "id": "ana-test-ghost-1", "record_type": "analysis", "kind": "identification_hypothesis",
        "title": T + "Draught and lamp reflection proposed for the staircase report", "about": ["rpt-test-ghost-1"],
        "author": {"type": "organization", "name": "Invented test author"}, "date": vo("1953-02-01", "February 1953"),
        "method": NOTE, "evidence_docs": ["doc-test-ghost-1", UFO_DOC],
        "points": [{"claim": "A lamp on the landing could reflect in the stair window (invented).",
                    "evidence": [{"ref": "doc-test-ghost-1", "pages": "invented"}], "bearing": "supports"},
                   {"claim": "The method of this test analysis is compared with one in a ufo-topic record.",
                    "evidence": [{"ref": UFO_DOC, "pages": "p. 1"}], "bearing": "neutral"}],
        "record_meta": META}),
    ("analyses", "1953", {
        "id": "ana-test-ghost-2", "record_type": "analysis", "kind": "identification_hypothesis",
        "title": T + "Witness account kept as reported for the staircase report", "about": ["rpt-test-ghost-1"],
        "author": {"type": "organization", "name": "Invented test author"}, "date": vo("1953-03-01", "March 1953"),
        "method": NOTE, "responds_to": ["ana-test-ghost-1"], "response_stance": {"ana-test-ghost-1": "disagrees"},
        "points": [{"claim": "The lamp was not lit that night (invented).",
                    "evidence": [{"ref": "doc-test-ghost-1", "pages": "invented"}], "bearing": "complicates"}],
        "record_meta": META}),
]


def main():
    n = 0
    for folder, year, rec in RECORDS:
        d = os.path.join(OUT, folder, year) if year else os.path.join(OUT, folder)
        os.makedirs(d, exist_ok=True)
        name = (rec["id"][4:] if folder == "events" else rec["id"].replace(":", ".")) + ".yaml"
        with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("# INVENTED TEST DATA for the split trial; never copy into data/.\n")
            yaml.safe_dump(rec, fh, sort_keys=False, allow_unicode=True, width=120)
        n += 1
    print(f"wrote {n} invented test records to {OUT}")


if __name__ == "__main__":
    main()
