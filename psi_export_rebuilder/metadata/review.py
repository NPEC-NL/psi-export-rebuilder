"""Two-stage metadata review helpers.

Stage 1 (metadata-init) generates researcher-facing templates:
- external_metadata_template.csv
- dataset_metadata_template.json

Stage 2 (metadata-build) consumes the filled templates and strips all helper
metadata (definitions/examples/formats) before generating final bundle metadata.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.metadata.observation_units import _infer_study_id

MIAPPE_VERSION = "1.2"

DEFAULT_HADES_STUDY_VALUES = {
    "contactInst": "Utrecht University",
    "locationCountry": "NL",
    "siteName": "Netherlands Plant Eco-phenotyping Centre (NPEC)",
    "locationLatitude": "52.0850866",
    "locationLongitude": "5.1686079",
    "locationAltitude": "1.90m",
    "obsUnitLevelHierarchy": "plate>plant",
    "growthFacilityDesc": (
        "Controlled-environment indoor growth chamber system integrated into the HADES automated "
        "phenotyping platform, with robotic plate transfer between stratification storage, climate-controlled "
        "growth units, imaging stations, and sterile liquid-handling modules."
    ),
    "growthFacilityType": "CO_715:0000189",
}


@dataclass(frozen=True)
class ReviewTemplatePaths:
    review_dir: Path
    dataset_template_json: Path
    external_template_csv: Path
    trayprofiles_review_csv: Path


# Definitions/examples/formats adapted from the official MIAPPE v1.2 checklist/data model.
MIAPPE_FIELD_SPECS: dict[str, dict[str, dict[str, str]]] = {
    "investigation": {
        "investigationId": {
            "label": "Investigation unique ID",
            "definition": "Identifier comprising the unique name of the institution/database hosting the submission of the investigation data, and the accession number of the investigation in that institution.",
            "example": "EBI:12345678",
            "format": "Unique identifier",
        },
        "investigationTitle": {
            "label": "Investigation title",
            "definition": "Human-readable string summarising the investigation.",
            "example": "Adaptation of Maize to Temperate Climates: Mid-Density Genome-Wide Association...",
            "format": "Free text (short)",
        },
        "investigationDescription": {
            "label": "Investigation description",
            "definition": "Human-readable text describing the investigation in more detail.",
            "example": "The migration of maize from tropical to temperate climates was accompanied by a dramatic evolution in flowering time.",
            "format": "Free text",
        },
        "submissionDate": {
            "label": "Submission date",
            "definition": "Date of submission of the dataset presently being described to a host repository.",
            "example": "2026-04-06",
            "format": "Date/Time (ISO 8601, optional time zone)",
        },
        "publicReleaseDate": {
            "label": "Public release date",
            "definition": "Date of first public release of the dataset presently being described.",
            "example": "2026-05-01",
            "format": "Date/Time (ISO 8601, optional time zone)",
        },
        "license": {
            "label": "License",
            "definition": "License for the reuse of the data associated with this investigation. The Creative Commons licenses cover most use cases and are recommended.",
            "example": "CC BY 4.0",
            "format": "Unique identifier",
        },
        "miappeVersion": {
            "label": "MIAPPE version",
            "definition": "The version of MIAPPE used.",
            "example": "1.2",
            "format": "Version number",
        },
        "associatedPublication": {
            "label": "Associated publication",
            "definition": "An identifier for a literature publication where the investigation is described. Use of DOIs is recommended.",
            "example": "doi:10.1371/journal.pone.0071377",
            "format": "DOI",
            "cardinality": "0+",
        },
    },
    "study": {
        "studyId": {
            "label": "Study unique ID",
            "definition": "Unique identifier comprising the name or identifier for the institution/database hosting the submission of the study data, and the identifier of the study in that institution.",
            "example": "EBI:12345678 ; http://phenome-fppn.fr/maugio/2013/t2351",
            "format": "Unique identifier",
        },
        "studyTitle": {
            "label": "Study title",
            "definition": "Name, human-readable text summarising the study.",
            "example": "Maugio 2022",
            "format": "Free text (short)",
        },
        "studyDescription": {
            "label": "Study description",
            "definition": "Human-readable text describing the study.",
            "example": "2002 evaluation of male and female flowering time for a panel of 375 maize lines...",
            "format": "Free text",
        },
        "studyStartDate": {
            "label": "Start date of study",
            "definition": "Date and, if relevant, time when the experiment started.",
            "example": "2002-04-04 ; 2006-09-27T10:23:21+00:00",
            "format": "Date/Time (ISO 8601, optional time zone)",
        },
        "studyEndDate": {
            "label": "End date of study",
            "definition": "Date and, if relevant, time when the experiment ended.",
            "example": "2002-10-14",
            "format": "Date/Time (ISO 8601, optional time zone)",
        },
        "contactInst": {
            "label": "Contact institution",
            "definition": "Name and address of the institution responsible for the study.",
            "example": "UMR de Génétique Végétale, INRA – Université Paris-Sud – CNRS, Gif-sur-Yvette, France",
            "format": "Free text (short)",
        },
        "locationCountry": {
            "label": "Geographic location (country)",
            "definition": "The country where the experiment took place, either as a full name or preferably as a 2-letter code.",
            "example": "FR",
            "format": "Country name or 2-letter code (ISO 3166)",
        },
        "siteName": {
            "label": "Experimental site name",
            "definition": "The name of the natural site, experimental field, greenhouse, phenotyping facility, etc. where the experiment took place.",
            "example": "INRA, UE Diascope - Chemin de Mezouls - Domaine expérimental de Melgueil - 34130 Mauguio – France",
            "format": "Free text (short)",
        },
        "locationLatitude": {
            "label": "Geographic location (latitude)",
            "definition": "Latitude of the experimental site in degrees, in decimal format.",
            "example": "43.619264",
            "format": "Degrees in the decimal format (ISO 6709)",
        },
        "locationLongitude": {
            "label": "Geographic location (longitude)",
            "definition": "Longitude of the experimental site in degrees, in decimal format.",
            "example": "3.967454",
            "format": "Degrees in the decimal format (ISO 6709)",
        },
        "locationAltitude": {
            "label": "Geographic location (altitude)",
            "definition": "Altitude of the experimental site, provided in metres (m).",
            "example": "100 m",
            "format": "Numeric + unit abbreviation",
        },
        "expeDesignDesc": {
            "label": "Description of the experimental design",
            "definition": "Short description of the experimental design, possibly including statistical design.",
            "example": "Lines were repeated twice at each location using a complete block design.",
            "format": "Free text",
        },
        "expeDesignType": {
            "label": "Type of experimental design",
            "definition": "Type of experimental design of the study, in the form of an accession number from the Crop Ontology.",
            "example": "CO_715:0000145",
            "format": 'Crop Ontology term (subclass of "CO_715:0000003")',
        },
        "obsUnitLevelHierarchy": {
            "label": "Observation unit level hierarchy",
            "definition": "Hierarchy of the different levels of repetitions between each others.",
            "example": "block>rep>plot",
            "format": "Formatted text (level>level)",
        },
        "obsUnitDesc": {
            "label": "Observation unit description",
            "definition": "General description of the observation units in the study.",
            "example": "Observation units consisted in individual plots themselves consisting of a row of 15 plants...",
            "format": "Free text",
        },
        "growthFacilityDesc": {
            "label": "Description of growth facility",
            "definition": "Short description of the facility in which the study was carried out.",
            "example": "field environment condition ; NA",
            "format": "Free text (short)",
        },
        "growthFacilityType": {
            "label": "Type of growth facility",
            "definition": "Type of growth facility in which the study was carried out, in the form of an accession number from the Crop Ontology.",
            "example": "CO_715:0000162",
            "format": 'Crop Ontology term (subclass of "CO_715:0000005")',
        },
        "culturalPractice": {
            "label": "Cultural practices",
            "definition": "General description of the cultural practices of the study.",
            "example": "Irrigation was applied according needs during summer to prevent water stress.",
            "format": "Free text",
        },
        "expeDesignMap": {
            "label": "Map of experimental design",
            "definition": "Representation of the experimental design.",
            "example": "https://urgi.versailles.inra.fr/files/ephesis/181000503/181000503_plan.xls",
            "format": "URL or File name (of GIS or tabular file like csv or tsv)",
            "cardinality": "0+",
        },
    },
    "person": {
        "personName": {
            "label": "Person name",
            "definition": "The name of the person (either full name or as used in scientific publications).",
            "example": "Ines Chaves",
            "format": "Name",
            "cardinality": "1",
        },
        "personEmail": {
            "label": "Person email",
            "definition": "The electronic mail address of the person.",
            "example": "ichaves@itqb.unl.pt",
            "format": "Email address",
            "cardinality": "0-1",
        },
        "personId": {
            "label": "Person ID",
            "definition": "An identifier for the data submitter. If that submitter is an individual, ORCID identifiers are recommended.",
            "example": "orcid.org/0000-0001-6494-0008",
            "format": "Unique identifier",
            "cardinality": "0-1",
        },
        "personRole": {
            "label": "Person role",
            "definition": "Type of contribution of the person to the investigation.",
            "example": "data submitter ; author ; corresponding author",
            "format": "Free text (short)",
            "cardinality": "1+",
        },
        "personAffiliation": {
            "label": "Person affiliation",
            "definition": "The institution the person belongs to.",
            "example": "ITQB, Portugal ; grid.10772.33",
            "format": "Free text (short)",
            "cardinality": "1+",
        },
    },
}


def _template_entry(*, value: Any = "", spec: Mapping[str, str], notes: str | None = None) -> dict[str, Any]:
    out = {
        "value": value,
        "label": spec["label"],
        "definition": spec["definition"],
        "example": spec["example"],
        "format": spec["format"],
    }
    if spec.get("cardinality"):
        out["cardinality"] = spec["cardinality"]
    if notes:
        out["notes"] = notes
    return out


def _infer_defaults(user_export_root: Path) -> tuple[str, str, str]:
    adapter = HadesAdapter(user_export_root)
    tray = adapter.load_trayprofiles()
    study_ids = sorted({_infer_study_id(tray_id) for tray_id in tray.keys()})
    study_id = study_ids[0] if study_ids else user_export_root.name
    dataset_id = f"hades-{study_id}-v1"
    title = f"HADES experiment {study_id} rebuilt bundle"
    return dataset_id, title, study_id


def build_dataset_metadata_template(
    *,
    user_export_root: Path,
    dataset_id: str | None = None,
    title: str | None = None,
    version: str = "0.0.1",
) -> dict[str, Any]:
    default_dataset_id, default_title, default_study_id = _infer_defaults(Path(user_export_root))
    dataset_id = dataset_id or default_dataset_id
    title = title or default_title

    investigation = {
        "investigationId": _template_entry(value=dataset_id, spec=MIAPPE_FIELD_SPECS["investigation"]["investigationId"]),
        "investigationTitle": _template_entry(value=title, spec=MIAPPE_FIELD_SPECS["investigation"]["investigationTitle"]),
        "investigationDescription": _template_entry(spec=MIAPPE_FIELD_SPECS["investigation"]["investigationDescription"]),
        "submissionDate": _template_entry(spec=MIAPPE_FIELD_SPECS["investigation"]["submissionDate"]),
        "publicReleaseDate": _template_entry(spec=MIAPPE_FIELD_SPECS["investigation"]["publicReleaseDate"]),
        "license": _template_entry(spec=MIAPPE_FIELD_SPECS["investigation"]["license"], notes="Required for release-quality metadata."),
        "miappeVersion": _template_entry(value=MIAPPE_VERSION, spec=MIAPPE_FIELD_SPECS["investigation"]["miappeVersion"]),
        "associatedPublication": _template_entry(spec=MIAPPE_FIELD_SPECS["investigation"]["associatedPublication"]),
    }
    study = {
        "studyId": _template_entry(value=default_study_id, spec=MIAPPE_FIELD_SPECS["study"]["studyId"]),
        "studyTitle": _template_entry(value=f"HADES study {default_study_id}", spec=MIAPPE_FIELD_SPECS["study"]["studyTitle"]),
        "studyDescription": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["studyDescription"]),
        "studyStartDate": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["studyStartDate"]),
        "studyEndDate": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["studyEndDate"]),
        "contactInst": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["contactInst"], spec=MIAPPE_FIELD_SPECS["study"]["contactInst"]),
        "locationCountry": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["locationCountry"], spec=MIAPPE_FIELD_SPECS["study"]["locationCountry"]),
        "siteName": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["siteName"], spec=MIAPPE_FIELD_SPECS["study"]["siteName"]),
        "locationLatitude": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["locationLatitude"], spec=MIAPPE_FIELD_SPECS["study"]["locationLatitude"]),
        "locationLongitude": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["locationLongitude"], spec=MIAPPE_FIELD_SPECS["study"]["locationLongitude"]),
        "locationAltitude": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["locationAltitude"], spec=MIAPPE_FIELD_SPECS["study"]["locationAltitude"]),
        "expeDesignDesc": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["expeDesignDesc"]),
        "expeDesignType": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["expeDesignType"]),
        "obsUnitLevelHierarchy": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["obsUnitLevelHierarchy"], spec=MIAPPE_FIELD_SPECS["study"]["obsUnitLevelHierarchy"]),
        "obsUnitDesc": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["obsUnitDesc"]),
        "growthFacilityDesc": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["growthFacilityDesc"], spec=MIAPPE_FIELD_SPECS["study"]["growthFacilityDesc"]),
        "growthFacilityType": _template_entry(value=DEFAULT_HADES_STUDY_VALUES["growthFacilityType"], spec=MIAPPE_FIELD_SPECS["study"]["growthFacilityType"]),
        "culturalPractice": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["culturalPractice"]),
        "expeDesignMap": _template_entry(spec=MIAPPE_FIELD_SPECS["study"]["expeDesignMap"]),
    }
    investigation["associatedPublication"]["value"] = []
    study["expeDesignMap"]["value"] = []

    person_template = {
        key: _template_entry(spec=spec) for key, spec in MIAPPE_FIELD_SPECS["person"].items()
    }
    # MIAPPE Person is a repeated entity.  Keep one JSON object per person and
    # represent 1+ fields structurally as arrays; do not align parallel people
    # with a shared delimiter.
    person_template["personRole"]["value"] = ["data submitter"]
    person_template["personAffiliation"]["value"] = []

    return {
        "_template_type": "psi-export-rebuilder-dataset-metadata-template",
        "_template_version": "1.1",
        "_instructions": [
            "Fill the `value` entries only. Keep definitions/examples/formats/cardinality for guidance.",
            "Stage 2 (`metadata-build`) strips all helper fields and writes only the submitted values into dataset.json.",
            "Persons are represented as one object per person. Person role and affiliation are arrays because MIAPPE v1.2 allows one or more values for each; optional scalar fields such as Person ID stay attached to that person, so blanks do not shift later contacts.",
            "Do not encode multiple people as semicolon-aligned strings. Pre-release semicolon-packed templates are still normalized by Stage 2 for compatibility.",
        ],
        "bundle": {
            "dataset_id": {
                "value": dataset_id,
                "label": "Bundle dataset ID",
                "definition": "Stable identifier for the rebuilt FAIR bundle produced by psi-export-rebuilder.",
                "example": "hades-exp62-v1",
                "format": "Free text (identifier-like)",
            },
            "title": {
                "value": title,
                "label": "Bundle title",
                "definition": "Human-readable title for the rebuilt FAIR bundle.",
                "example": "HADES experiment exp62 rebuilt bundle",
                "format": "Free text (short)",
            },
            "version": {
                "value": version,
                "label": "Bundle version",
                "definition": "Version of the rebuilt metadata/data bundle. This is distinct from the software version.",
                "example": "1.0.0",
                "format": "Version number",
            },
            "citation": {
                "value": "",
                "label": "Citation",
                "definition": "Preferred citation text for the dataset bundle.",
                "example": "Pereira-Mendes et al. HADES dataset, DOI:...",
                "format": "Free text",
            },
        },
        "investigation": investigation,
        "study": study,
        "persons": [person_template],
    }


def write_dataset_metadata_template(
    *,
    user_export_root: Path,
    out_json: Path,
    dataset_id: str | None = None,
    title: str | None = None,
    version: str = "0.0.1",
) -> Path:
    template = build_dataset_metadata_template(
        user_export_root=user_export_root,
        dataset_id=dataset_id,
        title=title,
        version=version,
    )
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(template, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_json


def init_metadata_review(
    *,
    user_export_root: Path,
    out_dir: Path,
    dataset_id: str | None = None,
    title: str | None = None,
    version: str = "0.0.1",
    external_template_writer,
    trayprofile_review_writer=None,
) -> ReviewTemplatePaths:
    # ``out_dir`` is the review directory itself. Older releases added another
    # ``metadata_review`` component here, which produced confusing paths such as
    # ``metadata_review/metadata_review`` in guided dataset products.
    review_dir = Path(out_dir)
    review_dir.mkdir(parents=True, exist_ok=True)
    dataset_template_json = write_dataset_metadata_template(
        user_export_root=user_export_root,
        out_json=review_dir / "dataset_metadata_template.json",
        dataset_id=dataset_id,
        title=title,
        version=version,
    )
    external_template_csv = external_template_writer(user_export_root, review_dir / "external_metadata_template.csv")
    trayprofiles_review_csv = (
        trayprofile_review_writer(user_export_root, review_dir / "trayprofiles_review.csv")
        if trayprofile_review_writer is not None else review_dir / "trayprofiles_review.csv"
    )
    return ReviewTemplatePaths(
        review_dir=review_dir,
        dataset_template_json=dataset_template_json,
        external_template_csv=external_template_csv,
        trayprofiles_review_csv=trayprofiles_review_csv,
    )


def _extract_value(node: Any) -> Any:
    if isinstance(node, dict):
        if "value" in node:
            return node.get("value")
        return {k: _extract_value(v) for k, v in node.items() if not str(k).startswith("_")}
    if isinstance(node, list):
        return [_extract_value(v) for v in node]
    return node


PERSON_SCALAR_FIELDS = ("personName", "personEmail", "personId")
PERSON_MULTI_FIELDS = ("personRole", "personAffiliation")
PERSON_FIELDS = PERSON_SCALAR_FIELDS + PERSON_MULTI_FIELDS


def _split_legacy_aligned(value: Any) -> list[str]:
    """Split a legacy parallel-person field while preserving empty positions."""
    if value is None:
        return []
    if isinstance(value, list):
        return ["" if item is None else str(item).strip() for item in value]
    return [part.strip() for part in str(value).split(";")]


def _normalize_multi_value(value: Any) -> list[str]:
    """Normalize a MIAPPE 1+ field to a JSON list without empty values."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    # Semicolon is accepted only as a compatibility/convenience separator *within
    # one already-identified person*.  New templates serialize these fields as arrays.
    return [part.strip() for part in text.split(";") if part.strip()]


def _normalize_person_object(item: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in PERSON_SCALAR_FIELDS:
        value = _extract_value(item.get(field, ""))
        if isinstance(value, list):
            value = value[0] if value else ""
        out[field] = "" if value is None else str(value).strip()
    for field in PERSON_MULTI_FIELDS:
        out[field] = _normalize_multi_value(_extract_value(item.get(field, [])))
    return out


def normalize_persons(persons: Any) -> list[dict[str, Any]]:
    """Return one structured record per person, preserving MIAPPE cardinality.

    Current templates use one JSON object per person, scalar 0-1/1 fields, and
    arrays for 1+ role/affiliation fields.  Pre-public-release templates stored
    several people in one object as semicolon-aligned strings.  When the legacy
    personName field contains semicolons, its positions define the person axis;
    optional scalar fields are split with empty positions preserved (``id1;;id3``).

    A legacy single-person role such as ``author; data submitter`` is unambiguous
    when personName itself is scalar and is therefore normalized to a two-item list.
    """
    extracted = _extract_value(persons)
    if not isinstance(extracted, list):
        return []
    items = [item for item in extracted if isinstance(item, dict)]
    if not items:
        return []

    # Legacy packed layout used exactly one person object and semicolon-separated
    # names as the parallel-person axis.  Preserve empty cells in optional fields.
    if len(items) == 1:
        raw = items[0]
        raw_name = raw.get("personName", "")
        if isinstance(raw_name, str) and ";" in raw_name:
            names = _split_legacy_aligned(raw_name)
            n = len(names)
            aligned: dict[str, list[str]] = {}
            for field in PERSON_FIELDS:
                values = _split_legacy_aligned(raw.get(field, ""))
                if len(values) < n:
                    values.extend([""] * (n - len(values)))
                aligned[field] = values[:n]
            out: list[dict[str, Any]] = []
            for i in range(n):
                person = {
                    "personName": aligned["personName"][i],
                    "personEmail": aligned["personEmail"][i],
                    "personId": aligned["personId"][i],
                    "personRole": _normalize_multi_value(aligned["personRole"][i]),
                    "personAffiliation": _normalize_multi_value(aligned["personAffiliation"][i]),
                }
                if any(str(v).strip() if not isinstance(v, list) else bool(v) for v in person.values()):
                    out.append(person)
            return out

    out = []
    for item in items:
        person = _normalize_person_object(item)
        if any(str(v).strip() if not isinstance(v, list) else bool(v) for v in person.values()):
            out.append(person)
    return out


MIAPPE_MULTI_FIELDS = {
    "investigation": ("associatedPublication",),
    "study": ("expeDesignMap",),
}


def _normalize_section_multi_values(section_name: str, value: Any) -> dict[str, Any]:
    section = _extract_value(value)
    if not isinstance(section, dict):
        return {}
    for field in MIAPPE_MULTI_FIELDS.get(section_name, ()):
        section[field] = _normalize_multi_value(section.get(field, []))
    return section


def load_filled_dataset_metadata(path: Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        "bundle": _extract_value(raw.get("bundle", {})),
        "investigation": _normalize_section_multi_values("investigation", raw.get("investigation", {})),
        "study": _normalize_section_multi_values("study", raw.get("study", {})),
        "persons": normalize_persons(raw.get("persons", [])),
    }


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == "" or value.strip().upper() in {"TBD", "TODO", "CHANGE_ME"}
    if isinstance(value, (list, tuple, set)):
        return len(value) == 0
    return False


def validate_filled_dataset_metadata(meta: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    bundle = dict(meta.get("bundle", {}))
    investigation = dict(meta.get("investigation", {}))
    study = dict(meta.get("study", {}))

    required_paths = [
        ("bundle.dataset_id", bundle.get("dataset_id")),
        ("bundle.title", bundle.get("title")),
        ("bundle.version", bundle.get("version")),
        ("bundle.citation", bundle.get("citation")),
        ("investigation.investigationId", investigation.get("investigationId")),
        ("investigation.investigationTitle", investigation.get("investigationTitle")),
        ("investigation.license", investigation.get("license")),
        ("investigation.miappeVersion", investigation.get("miappeVersion")),
        ("study.studyId", study.get("studyId")),
        ("study.studyTitle", study.get("studyTitle")),
    ]
    for path, value in required_paths:
        if _is_missing(value):
            errors.append(f"Missing required metadata field: {path}")

    persons = normalize_persons(meta.get("persons", []))
    if persons:
        for i, person in enumerate(persons, start=1):
            if _is_missing(person.get("personName")):
                errors.append(f"persons[{i - 1}].personName is required for a populated person entry.")
            # MIAPPE v1.2 cardinality is 1+ for role and affiliation.  We keep
            # these checks scoped to populated person entries so an empty template
            # card can simply be removed during review.
            if not person.get("personRole"):
                errors.append(f"persons[{i - 1}].personRole requires at least one value (MIAPPE cardinality 1+).")
            if not person.get("personAffiliation"):
                errors.append(f"persons[{i - 1}].personAffiliation requires at least one value (MIAPPE cardinality 1+).")

    return errors
