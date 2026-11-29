"""Source URLs, identifiers and citation text in one place.

Everything the dashboard fetches comes from an official, documented public
endpoint. Pages quote these strings in their Methods sections.
"""

from __future__ import annotations

MEDICAID_DKAN = "https://data.medicaid.gov/api/1"
PI_DATASET_ID = "6165f45b-ca93-5bb5-9d06-db29c692a360"
NEW_ADULT_ENROLL_DATASET_ID = "6c114b2c-cb83-559b-832f-4d8b06d6c1b9"

FMR_FIRST_FY = 2014
FMR_LAST_FY = 2025


def fmr_zip_url(fy: int) -> str:
    # medicaid.gov moved the folder between FY2017 and FY2018 releases.
    folder = (
        "medicaid/downloads"
        if fy <= 2017
        else "medicaid/financial-management/downloads"
    )
    return f"https://www.medicaid.gov/{folder}/financial-management-report-fy{fy}.zip"


HCRIS_API = "https://data.cms.gov/data-api/v1/dataset/{dataset_id}/data"
HCRIS_COLUMNS = [
    "Provider CCN",
    "State Code",
    "Fiscal Year Begin Date",
    "Fiscal Year End Date",
    "Cost of Charity Care",
    "Total Bad Debt Expense",
    "Cost of Uncompensated Care",
    "Total Unreimbursed and Uncompensated Care",
    "Total Costs",
]

SAHIE_URL = (
    "https://www2.census.gov/programs-surveys/sahie/datasets/time-series/"
    "estimates-acs/sahie-{year}-csv.zip"
)
SAHIE_FIRST_YEAR = 2012
SAHIE_LAST_YEAR = 2024

ACS_API = "https://api.census.gov/data/{year}/acs/acs1"
ACS_FIRST_YEAR = 2012
ACS_LAST_YEAR = 2025

EHBS_URL = (
    "https://files.kff.org/attachment/Tables-EHBS-{year}-Section-{n:02d}.xlsx"
)
EHBS_LATEST_YEAR = 2026

NHE_SUMMARY_URL = "https://www.cms.gov/files/zip/nhe-summary-including-share-gdp-cy-1960-2024.zip"

OEP_URL = (
    "https://www.cms.gov/files/zip/{year}-oep-state-level-public-use-file.zip"
)
OEP_YEARS = range(2020, 2027)

CITATIONS = {
    "cms_pi": (
        "CMS, State Medicaid and CHIP Applications, Eligibility "
        "Determinations, and Enrollment Data (data.medicaid.gov)",
        "https://data.medicaid.gov/dataset/" + PI_DATASET_ID,
    ),
    "cms64_adult": (
        "CMS, Medicaid Enrollment - New Adult Group (CMS-64 reports, "
        "data.medicaid.gov)",
        "https://data.medicaid.gov/dataset/" + NEW_ADULT_ENROLL_DATASET_ID,
    ),
    "fmr": (
        "CMS, Medicaid Financial Management Report (CMS-64 net expenditures), "
        "FY2014-FY2025 (medicaid.gov)",
        "https://www.medicaid.gov/medicaid/financial-management/"
        "state-expenditure-reporting-for-medicaid-chip/expenditure-reports-mbescbes/index.html",
    ),
    "hcris": (
        "CMS, Hospital Provider Cost Report (HCRIS-derived, data.cms.gov)",
        "https://data.cms.gov/provider-compliance/cost-report/hospital-provider-cost-report",
    ),
    "sahie": (
        "U.S. Census Bureau, Small Area Health Insurance Estimates (SAHIE)",
        "https://www.census.gov/programs-surveys/sahie.html",
    ),
    "acs": (
        "U.S. Census Bureau, ACS 1-year table B27016",
        "https://data.census.gov/table/ACSDT1Y2023.B27016",
    ),
    "ehbs": (
        "KFF Employer Health Benefits Survey, 2026",
        "https://www.kff.org/health-costs/2026-employer-health-benefits-survey/",
    ),
    "nhe": (
        "CMS Office of the Actuary, National Health Expenditure Data "
        "(historical)",
        "https://www.cms.gov/data-research/statistics-trends-and-reports/"
        "national-health-expenditure-data/historical",
    ),
    "oep": (
        "CMS, Marketplace Open Enrollment Period Public Use Files "
        "(state level)",
        "https://www.cms.gov/data-research/statistics-trends-reports/"
        "marketplace-products/2024-marketplace-open-enrollment-period-public-use-files",
    ),
    "kff_benchmark": (
        "KFF, Marketplace Average Monthly Benchmark Premiums",
        "https://www.kff.org/affordable-care-act/state-indicator/"
        "marketplace-average-benchmark-premiums/",
    ),
    "kff_expansion": (
        "KFF, Status of State Action on the Medicaid Expansion Decision",
        "https://www.kff.org/medicaid/state-indicator/"
        "state-activity-around-expanding-medicaid-under-the-affordable-care-act/",
    ),
}
