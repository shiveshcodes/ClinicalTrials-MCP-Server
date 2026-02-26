#!/usr/bin/env python3
"""ClinicalTrials.gov MCP Server — built on the v2 REST API (no pytrials dependency)."""

from mcp.server.fastmcp import FastMCP
import httpx
import json
import os
import csv
from datetime import datetime

BASE_URL = "https://clinicaltrials.gov/api/v2"
MAX_OUTPUT_CHARS = 8000
CSV_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(CSV_DIR, exist_ok=True)

mcp = FastMCP("ClinicalTrials-MCP-Server")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _api_get(endpoint: str, params: dict | None = None) -> dict:
    """Make a GET request to the ClinicalTrials.gov v2 API."""
    with httpx.Client(timeout=30) as client:
        resp = client.get(f"{BASE_URL}{endpoint}", params=params)
        resp.raise_for_status()
        return resp.json()


def _flatten_study(study: dict) -> dict:
    """Flatten a nested study JSON into a single-level dict for display/CSV."""
    proto = study.get("protocolSection", {})
    ident = proto.get("identificationModule", {})
    status = proto.get("statusModule", {})
    sponsor = proto.get("sponsorCollaboratorsModule", {})
    design = proto.get("designModule", {})
    arms = proto.get("armsInterventionsModule", {})
    conditions = proto.get("conditionsModule", {})
    description = proto.get("descriptionModule", {})
    eligibility = proto.get("eligibilityModule", {})
    contacts = proto.get("contactsLocationsModule", {})
    outcomes = proto.get("outcomesModule", {})
    dates = status.get("startDateStruct", {})
    completion = status.get("completionDateStruct", {})
    primary_completion = status.get("primaryCompletionDateStruct", {})
    derived = study.get("derivedSection", {})

    lead = sponsor.get("leadSponsor", {})
    collabs = sponsor.get("collaborators", [])
    interventions = arms.get("interventions", [])
    intervention_names = [i.get("name", "") for i in interventions]
    intervention_types = [i.get("type", "") for i in interventions]

    condition_list = conditions.get("conditions", [])
    keyword_list = conditions.get("keywords", [])

    phases = design.get("phases", [])
    enrollment_info = design.get("enrollmentInfo", {})

    locations = contacts.get("locations", [])
    location_strs = []
    for loc in locations[:5]:
        parts = [loc.get("facility", ""), loc.get("city", ""), loc.get("state", ""), loc.get("country", "")]
        location_strs.append(", ".join(p for p in parts if p))

    primary_outcomes = outcomes.get("primaryOutcomes", [])
    secondary_outcomes = outcomes.get("secondaryOutcomes", [])

    return {
        "NCT ID": ident.get("nctId", ""),
        "Title": ident.get("briefTitle", ""),
        "Official Title": ident.get("officialTitle", ""),
        "Status": status.get("overallStatus", ""),
        "Start Date": dates.get("date", ""),
        "Primary Completion": primary_completion.get("date", ""),
        "Completion Date": completion.get("date", ""),
        "Last Update Posted": status.get("lastUpdatePostDateStruct", {}).get("date", ""),
        "Study First Posted": status.get("studyFirstPostDateStruct", {}).get("date", ""),
        "Sponsor": lead.get("name", ""),
        "Sponsor Type": lead.get("class", ""),
        "Collaborators": "; ".join(c.get("name", "") for c in collabs),
        "Conditions": "; ".join(condition_list),
        "Keywords": "; ".join(keyword_list),
        "Interventions": "; ".join(intervention_names),
        "Intervention Types": "; ".join(intervention_types),
        "Phases": "; ".join(phases) if phases else "N/A",
        "Enrollment": enrollment_info.get("count", ""),
        "Enrollment Type": enrollment_info.get("type", ""),
        "Study Type": design.get("studyType", proto.get("designModule", {}).get("studyType", "")),
        "Brief Summary": description.get("briefSummary", ""),
        "Eligibility Criteria": (eligibility.get("eligibilityCriteria", "") or "")[:500],
        "Sex": eligibility.get("sex", ""),
        "Min Age": eligibility.get("minimumAge", ""),
        "Max Age": eligibility.get("maximumAge", ""),
        "Locations": "; ".join(location_strs) if location_strs else "",
        "Primary Outcomes": "; ".join(o.get("measure", "") for o in primary_outcomes[:3]),
        "Secondary Outcomes": "; ".join(o.get("measure", "") for o in secondary_outcomes[:3]),
    }


def _format_studies(studies: list[dict], compact: bool = False) -> str:
    """Format a list of flattened study dicts for display."""
    if not studies:
        return "No studies found."

    lines = []
    for i, s in enumerate(studies, 1):
        if compact:
            lines.append(
                f"{i}. **{s['NCT ID']}** — {s['Title']}\n"
                f"   Status: {s['Status']} | Sponsor: {s['Sponsor']} | Phase: {s['Phases']}\n"
                f"   Conditions: {s['Conditions']}\n"
                f"   Interventions: {s['Interventions']}\n"
                f"   Posted: {s['Study First Posted']} | Updated: {s['Last Update Posted']}\n"
            )
        else:
            lines.append(f"{'='*60}\nStudy {i}: {s['NCT ID']}\n{'='*60}")
            for key, val in s.items():
                if val:
                    lines.append(f"  {key}: {val}")
            lines.append("")

    output = "\n".join(lines)
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + "\n...[Output truncated]"
    return output + f"\n\n--- Total: {len(studies)} studies ---"


def _save_studies_csv(studies: list[dict], filename: str) -> str:
    """Save flattened studies to a CSV file and return the path."""
    if not studies:
        return ""
    filepath = os.path.join(CSV_DIR, filename)
    keys = studies[0].keys()
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(studies)
    return filepath


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def search_studies(
    query: str,
    sponsor: str | None = None,
    condition: str | None = None,
    intervention: str | None = None,
    status: str | None = None,
    phase: str | None = None,
    sort: str = "LastUpdatePostDate:desc",
    max_results: int = 10,
    save_csv: bool = False,
    filename: str = "search_results.csv",
) -> str:
    """
    Search ClinicalTrials.gov studies with powerful filtering.

    Args:
        query: Free-text search (e.g. "lung cancer", "mRNA vaccine").
        sponsor: Filter by lead sponsor name (e.g. "Pfizer", "NIH").
        condition: Filter by condition/disease (e.g. "Diabetes").
        intervention: Filter by intervention/drug name (e.g. "pembrolizumab").
        status: Comma-separated statuses: RECRUITING, NOT_YET_RECRUITING, COMPLETED,
                ACTIVE_NOT_RECRUITING, TERMINATED, WITHDRAWN, SUSPENDED, ENROLLING_BY_INVITATION.
        phase: Comma-separated phases: EARLY_PHASE1, PHASE1, PHASE2, PHASE3, PHASE4, NA.
        sort: Sort field:direction. Fields: LastUpdatePostDate, StudyFirstPostDate,
              EnrollmentCount. Direction: asc or desc. Default: LastUpdatePostDate:desc.
        max_results: Number of results (1-200, default 10).
        save_csv: Save results to CSV file.
        filename: CSV filename (saved in data/ directory).

    Returns:
        Formatted study results.
    """
    params = {"pageSize": min(max_results, 200)}

    # Build query.cond, query.intr, query.spons, query.term
    if query:
        params["query.term"] = query
    if sponsor:
        params["query.spons"] = sponsor
    if condition:
        params["query.cond"] = condition
    if intervention:
        params["query.intr"] = intervention
    if status:
        params["filter.overallStatus"] = status
    if phase:
        params["filter.phase"] = phase
    if sort:
        params["sort"] = sort

    try:
        data = _api_get("/studies", params)
    except httpx.HTTPStatusError as e:
        return f"API error: {e.response.status_code} — {e.response.text[:500]}"
    except Exception as e:
        return f"Error: {str(e)}"

    raw_studies = data.get("studies", [])
    studies = [_flatten_study(s) for s in raw_studies]
    total_count = data.get("totalCount", len(studies))

    result = f"Found {total_count} total studies (showing {len(studies)}):\n\n"
    result += _format_studies(studies, compact=True)

    if save_csv and studies:
        path = _save_studies_csv(studies, filename)
        result += f"\n\nSaved to: {path}"

    return result


@mcp.tool()
def get_study(nct_id: str) -> str:
    """
    Get full details for a study by its NCT ID.

    Args:
        nct_id: The NCT identifier (e.g. "NCT07431853").

    Returns:
        Detailed study information.
    """
    try:
        data = _api_get(f"/studies/{nct_id}")
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return f"Study {nct_id} not found."
        return f"API error: {e.response.status_code} — {e.response.text[:500]}"
    except Exception as e:
        return f"Error: {str(e)}"

    study = _flatten_study(data)
    return _format_studies([study], compact=False)


@mcp.tool()
def get_studies_batch(nct_ids: list[str]) -> str:
    """
    Get details for multiple studies by NCT IDs.

    Args:
        nct_ids: List of NCT identifiers (max 20).

    Returns:
        Details for each study found.
    """
    results = []
    for nct_id in nct_ids[:20]:
        try:
            data = _api_get(f"/studies/{nct_id.strip()}")
            results.append(_flatten_study(data))
        except Exception:
            results.append({"NCT ID": nct_id, "Title": "NOT FOUND", "Status": ""})
    return _format_studies(results, compact=False)


@mcp.tool()
def get_study_count(
    query: str | None = None,
    sponsor: str | None = None,
    condition: str | None = None,
    intervention: str | None = None,
    status: str | None = None,
    phase: str | None = None,
) -> str:
    """
    Get the total count of studies matching filters (no study data returned).

    Args:
        query: Free-text search.
        sponsor: Filter by sponsor.
        condition: Filter by condition.
        intervention: Filter by intervention.
        status: Comma-separated statuses.
        phase: Comma-separated phases.

    Returns:
        Total count of matching studies.
    """
    params = {"pageSize": 0, "countTotal": "true"}
    if query:
        params["query.term"] = query
    if sponsor:
        params["query.spons"] = sponsor
    if condition:
        params["query.cond"] = condition
    if intervention:
        params["query.intr"] = intervention
    if status:
        params["filter.overallStatus"] = status
    if phase:
        params["filter.phase"] = phase

    try:
        data = _api_get("/studies", params)
    except Exception as e:
        return f"Error: {str(e)}"

    total = data.get("totalCount", 0)
    filters_desc = ", ".join(f"{k}={v}" for k, v in params.items() if k not in ("pageSize", "countTotal"))
    return f"Total studies matching [{filters_desc}]: {total}"


@mcp.tool()
def compare_studies(nct_ids: list[str]) -> str:
    """
    Side-by-side comparison of 2-5 clinical trials.

    Args:
        nct_ids: List of 2-5 NCT identifiers.

    Returns:
        Comparison table.
    """
    if len(nct_ids) < 2:
        return "Please provide at least 2 NCT IDs to compare."

    studies = []
    for nct_id in nct_ids[:5]:
        try:
            data = _api_get(f"/studies/{nct_id.strip()}")
            studies.append(_flatten_study(data))
        except Exception:
            studies.append({"NCT ID": nct_id, "Title": "NOT FOUND"})

    if not studies:
        return "Could not retrieve any of the requested studies."

    compare_fields = [
        "NCT ID", "Title", "Status", "Sponsor", "Phases",
        "Conditions", "Interventions", "Enrollment",
        "Start Date", "Completion Date", "Primary Outcomes",
    ]

    lines = []
    for field in compare_fields:
        values = [s.get(field, "N/A") for s in studies]
        lines.append(f"**{field}**")
        for i, v in enumerate(values, 1):
            lines.append(f"  [{i}] {v}")
        lines.append("")

    return "\n".join(lines)


@mcp.tool()
def find_latest_by_sponsor(
    sponsor: str,
    status: str | None = None,
    max_results: int = 5,
) -> str:
    """
    Find the most recently filed studies by a specific sponsor.

    Args:
        sponsor: Sponsor name (e.g. "Pfizer", "Moderna", "NIH").
        status: Optional status filter.
        max_results: Number of results (default 5).

    Returns:
        Most recently posted studies by that sponsor.
    """
    params = {
        "query.spons": sponsor,
        "sort": "StudyFirstPostDate:desc",
        "pageSize": min(max_results, 50),
    }
    if status:
        params["filter.overallStatus"] = status

    try:
        data = _api_get("/studies", params)
    except Exception as e:
        return f"Error: {str(e)}"

    raw_studies = data.get("studies", [])
    studies = [_flatten_study(s) for s in raw_studies]
    total_count = data.get("totalCount", len(studies))

    result = f"Latest {len(studies)} studies by {sponsor} (of {total_count} total):\n\n"
    result += _format_studies(studies, compact=True)
    return result


@mcp.tool()
def search_by_location(
    condition: str,
    country: str = "United States",
    state: str | None = None,
    city: str | None = None,
    status: str = "RECRUITING",
    max_results: int = 10,
) -> str:
    """
    Find recruiting studies near a location.

    Args:
        condition: Condition to search for.
        country: Country (default: United States).
        state: Optional US state.
        city: Optional city.
        status: Status filter (default: RECRUITING).
        max_results: Number of results.

    Returns:
        Studies matching the location criteria.
    """
    params = {
        "query.cond": condition,
        "filter.overallStatus": status,
        "filter.geo": "",
        "sort": "LastUpdatePostDate:desc",
        "pageSize": min(max_results, 50),
    }

    # Build location filter via query.term with AREA syntax
    location_parts = []
    if city:
        location_parts.append(city)
    if state:
        location_parts.append(state)
    location_parts.append(country)
    params["query.locn"] = ", ".join(location_parts)
    del params["filter.geo"]

    try:
        data = _api_get("/studies", params)
    except Exception as e:
        return f"Error: {str(e)}"

    raw_studies = data.get("studies", [])
    studies = [_flatten_study(s) for s in raw_studies]

    result = f"Found {data.get('totalCount', 0)} studies for '{condition}' near {', '.join(location_parts)}:\n\n"
    result += _format_studies(studies, compact=True)
    return result


@mcp.tool()
def save_studies_csv(
    query: str,
    sponsor: str | None = None,
    condition: str | None = None,
    max_results: int = 50,
    filename: str = "studies_export.csv",
) -> str:
    """
    Search and save results to CSV.

    Args:
        query: Search query.
        sponsor: Sponsor filter.
        condition: Condition filter.
        max_results: Number of results (up to 200).
        filename: Output filename.

    Returns:
        Confirmation with file path and count.
    """
    params = {
        "pageSize": min(max_results, 200),
        "sort": "LastUpdatePostDate:desc",
    }
    if query:
        params["query.term"] = query
    if sponsor:
        params["query.spons"] = sponsor
    if condition:
        params["query.cond"] = condition

    try:
        data = _api_get("/studies", params)
    except Exception as e:
        return f"Error: {str(e)}"

    raw_studies = data.get("studies", [])
    studies = [_flatten_study(s) for s in raw_studies]

    if not studies:
        return "No studies found to save."

    path = _save_studies_csv(studies, filename)
    return f"Saved {len(studies)} studies to {path}"


@mcp.tool()
def list_saved_files() -> str:
    """List all saved CSV files in the data directory."""
    files = [f for f in os.listdir(CSV_DIR) if f.endswith(".csv")]
    if not files:
        return "No saved CSV files."
    lines = [f"Saved CSV files in {CSV_DIR}:"]
    for f in sorted(files):
        size = os.path.getsize(os.path.join(CSV_DIR, f))
        lines.append(f"  - {f} ({size:,} bytes)")
    return "\n".join(lines)


@mcp.tool()
def load_csv(filename: str) -> str:
    """
    Load and display a previously saved CSV file.

    Args:
        filename: Name of the CSV file.

    Returns:
        Formatted contents of the CSV.
    """
    if not filename.endswith(".csv"):
        filename += ".csv"
    filepath = os.path.join(CSV_DIR, filename)
    if not os.path.exists(filepath):
        return f"File not found: {filepath}"

    rows = []
    with open(filepath, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(dict(row))

    if not rows:
        return "CSV file is empty."

    return _format_studies(rows, compact=True)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

@mcp.prompt()
def search_trials_prompt() -> str:
    """Prompt for searching clinical trials"""
    return (
        "I can search ClinicalTrials.gov for you. Tell me:\n"
        "- A condition, drug, or keyword\n"
        "- Optional: sponsor, phase, status filters\n"
        "- Optional: sort preference (newest first is default)\n"
    )

@mcp.prompt()
def analyze_trial_prompt() -> str:
    """Prompt for analyzing a specific trial"""
    return (
        "I can fetch full details for any clinical trial.\n"
        "Give me the NCT ID (e.g. NCT07431853) and I'll retrieve everything.\n"
    )


if __name__ == "__main__":
    mcp.run()
