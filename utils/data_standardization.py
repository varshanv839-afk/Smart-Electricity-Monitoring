"""
Standardization & Source Registry metadata for all integrated datasets.

Preserves licensing, attribution, original units, and geographic granularity.
"""

from models import DataSource, db

SOURCE_DEFINITIONS = [
    {
        "source_key": "mendeley",
        "name": "Mendeley India Electricity Demand, Solar & Wind",
        "url": "https://data.mendeley.com/datasets/y58jknpgs8/2",
        "license_name": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": (
            "Mukherjee, D., Kalita, K., & Kumar, S. (IIT Guwahati / Power Grid Corp. of India). "
            "Electricity Demand, Solar and Wind Generation Data of India at 1-hour interval. "
            "DOI: 10.17632/y58jknpgs8 (v2). Licensed under CC BY 4.0."
        ),
        "geographic_coverage": "India (National & 5 Regional Grids)",
        "data_frequency": "Hourly (aggregated daily/monthly)",
        "measurement_unit": "MW (demand & generation)",
        "raw_dir": "data/mendeley",
        "notes": "National & regional hourly demand, solar, and wind generation.",
    },
    {
        "source_key": "zenodo",
        "name": "Zenodo Daily Electricity Demand – Indian States",
        "url": "https://zenodo.org/records/14983362",
        "license_name": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": (
            "Hunt, K., & Bloomfield, H. Daily electricity demand data for Indian states (2014–2024). "
            "Zenodo DOI: 10.5281/zenodo.14983362. Licensed under CC BY 4.0."
        ),
        "geographic_coverage": "Indian States (focus: Karnataka)",
        "data_frequency": "Daily",
        "measurement_unit": "MU (energy met) / MW (peak met & unmet)",
        "raw_dir": "data/zenodo",
        "notes": "Includes Karnataka.csv with weather variables and corrected state energy/peak files.",
    },
    {
        "source_key": "grid_sentinel",
        "name": "Grid-Sentinel National Grid Dataset",
        "url": "https://github.com/Deducinnamoroll/Grid-Sentinel/tree/main/Dataset",
        "license_name": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "attribution": (
            "Grid-Sentinel Open Dataset compiled from NLDC/Grid-India Power System Position reports "
            "under NDSAP. Repository: github.com/Deducinnamoroll/Grid-Sentinel. "
            "Licensed under CC BY-SA 4.0 (ShareAlike required)."
        ),
        "geographic_coverage": "India (National, Regional & State)",
        "data_frequency": "15-min SCADA / Hourly / Daily",
        "measurement_unit": "MW, MU, Hz (frequency), °C (weather)",
        "raw_dir": "data/grid_sentinel",
        "notes": "Grid frequency is never treated as household electricity consumption.",
    },
    {
        "source_key": "bescom",
        "name": "BESCOM OpenCity Bengaluru Electricity Data",
        "url": "https://data.opencity.in/dataset/?organization=bangalore-electricity-supply-company-limited",
        "license_name": "Check individual OpenCity dataset licence",
        "license_url": "https://data.opencity.in/",
        "attribution": (
            "Bangalore Electricity Supply Company Limited (BESCOM) datasets hosted on OpenCity.in. "
            "Verify individual dataset licence and redistribution terms at source."
        ),
        "geographic_coverage": "Bengaluru / BESCOM Jurisdiction (Karnataka)",
        "data_frequency": "Annual / Fiscal Year (FY)",
        "measurement_unit": "MU / kWh, Count (consumers/EV), Circuit-km (LT/HT)",
        "raw_dir": "data/bescom",
        "notes": "Includes Consumption, EV Consumption, LT Lines, and HT Lines datasets.",
    },
    {
        "source_key": "uci",
        "name": "UCI ElectricityLoadDiagrams2011–2014",
        "url": "https://archive.ics.uci.edu/dataset/321/electricityloaddiagrams20112014",
        "license_name": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": (
            "Trindade, A. (2015). ElectricityLoadDiagrams20112014. "
            "UCI Machine Learning Repository. DOI: 10.24432/C58C86. Licensed under CC BY 4.0."
        ),
        "geographic_coverage": "370 Real Client Meters (12 imported)",
        "data_frequency": "15-min (aggregated daily & monthly kWh)",
        "measurement_unit": "kWh (converted from 15-min kW × 0.25)",
        "raw_dir": "data/raw",
        "notes": "Original bills in INR are estimated using Indian slabs, never foreign tariffs.",
    },
]


def ensure_data_sources_registered():
    """Idempotently register all 5 dataset metadata records."""
    for defn in SOURCE_DEFINITIONS:
        existing = DataSource.query.filter_by(source_key=defn["source_key"]).first()
        if not existing:
            db.session.add(DataSource(**defn))
        else:
            existing.name = defn["name"]
            existing.url = defn["url"]
            existing.license_name = defn["license_name"]
            existing.license_url = defn["license_url"]
            existing.attribution = defn["attribution"]
            existing.raw_dir = defn["raw_dir"]
    db.session.commit()


def normalize_state_name(raw: str) -> str:
    """Standardize Indian state names across datasets."""
    s = str(raw or "").strip().replace("_", " ")
    mapping = {
        "karnataka": "Karnataka",
        "ka": "Karnataka",
        "maharashtra": "Maharashtra",
        "tamil nadu": "Tamil Nadu",
        "tamilnadu": "Tamil Nadu",
        "andhra pradesh": "Andhra Pradesh",
        "telangana": "Telangana",
        "kerala": "Kerala",
        "gujarat": "Gujarat",
        "rajasthan": "Rajasthan",
        "uttar pradesh": "Uttar Pradesh",
        "madhya pradesh": "Madhya Pradesh",
        "west bengal": "West Bengal",
        "delhi": "Delhi",
        "punjab": "Punjab",
        "haryana": "Haryana",
        "bihar": "Bihar",
        "odisha": "Odisha",
        "orissa": "Odisha",
    }
    return mapping.get(s.lower(), s.title())


def find_col(columns, candidates):
    """Find first matching column name (case-insensitive substring match)."""
    lower_map = {str(c).lower().strip(): c for c in columns}
    for cand in candidates:
        cand_l = cand.lower()
        if cand_l in lower_map:
            return lower_map[cand_l]
    for cand in candidates:
        cand_l = cand.lower()
        for lc, orig in lower_map.items():
            if cand_l in lc:
                return orig
    return None
