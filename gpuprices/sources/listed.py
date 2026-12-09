"""LISTED sources with official machine-readable price lists. Fetched once a day."""
from __future__ import annotations

import csv
import io
import os
import urllib.parse
import urllib.request

from .. import http
from ..models import LISTED, ON_DEMAND, RESERVED_1Y, RESERVED_3Y, SPOT, Quote
from . import DAY, FetchResult, Source

# --- Azure Retail Prices API (no auth) --------------------------------------
AZURE_REGION = os.environ.get("AZURE_REGION", "eastus")
AZURE_SKUS = {  # armSkuName -> (gpu, gpus per VM)
    "Standard_ND96isr_H100_v5": ("H100 SXM", 8),
    "Standard_ND96isr_H200_v5": ("H200", 8),
    "Standard_ND96amsr_A100_v4": ("A100 80GB", 8),
    "Standard_ND96asr_v4": ("A100 40GB", 8),
    "Standard_ND96isr_MI300X_v5": ("MI300X", 8),
    "Standard_ND128isr_NDR_GB200_v6": ("GB200", 4),
    "Standard_NC40ads_H100_v5": ("H100 NVL", 1),
    "Standard_NC80adis_H100_v5": ("H100 NVL", 2),
    "Standard_ND128isr_GB300_v6": ("GB300", 4),
}


def fetch_azure(state) -> FetchResult:
    skus = " or ".join(f"armSkuName eq '{s}'" for s in AZURE_SKUS)
    flt = (f"serviceName eq 'Virtual Machines' and (priceType eq 'Consumption' or priceType eq 'Reservation') "
           f"and armRegionName eq '{AZURE_REGION}' and ({skus})")
    url = "https://prices.azure.com/api/retail/prices?$filter=" + urllib.parse.quote(flt)
    quotes = []
    pages = 0
    while url and pages < 10:
        data = http.request(url).json()
        for it in data.get("Items", []):
            if "Windows" in it.get("productName", "") or "Low Priority" in it.get("skuName", ""):
                continue
            gpu, n = AZURE_SKUS.get(it.get("armSkuName"), (None, 0))
            if not gpu:
                continue
            price = it["retailPrice"]
            if it.get("type") == "Reservation":
                # Reservation prices are the total for the whole term.
                term = it.get("reservationTerm", "")
                tier, hours = {"1 Year": (RESERVED_1Y, 8760), "3 Years": (RESERVED_3Y, 26280)}.get(term, (None, 0))
                if not tier:
                    continue
                price = price / hours
            elif it.get("unitOfMeasure") == "1 Hour":
                tier = SPOT if "Spot" in it.get("skuName", "") else ON_DEMAND
            else:
                continue
            quotes.append(Quote("azure", LISTED, gpu, tier, round(price / n, 4),
                                gpus_per_unit=n, region=AZURE_REGION, raw_name=it["armSkuName"]))
        url = data.get("NextPageLink")
        pages += 1
    return FetchResult(quotes)


# --- AWS Price List Bulk API (no auth) --------------------------------------
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
AWS_TYPES = {
    "p5.48xlarge": ("H100 SXM", 8),
    "p5e.48xlarge": ("H200", 8),
    "p5en.48xlarge": ("H200", 8),
    "p6-b200.48xlarge": ("B200", 8),
    "p4de.24xlarge": ("A100 80GB", 8),
    "p4d.24xlarge": ("A100 40GB", 8),
    "p6-b300.48xlarge": ("B300", 8),
    "p5.4xlarge": ("H100 SXM", 1),
    "g6e.xlarge": ("L40S", 1),
    "g6e.48xlarge": ("L40S", 8),
    "trn2.48xlarge": ("Trainium2", 16),
    "trn1.32xlarge": ("Trainium", 16),
    "trn1.2xlarge": ("Trainium", 1),
    "inf2.48xlarge": ("Inferentia2", 12),
    "inf2.xlarge": ("Inferentia2", 1),
    "dl1.24xlarge": ("Gaudi", 8),
}
AWS_BASE = "https://pricing.us-east-1.amazonaws.com"


def fetch_aws(state) -> FetchResult:
    # Cheap check first: the region index names the current version. Skip the
    # large download entirely if it hasn't changed since our last fetch.
    idx = http.request(f"{AWS_BASE}/offers/v1.0/aws/AmazonEC2/current/region_index.json").json()
    region = idx["regions"][AWS_REGION]
    version_url = region["currentVersionUrl"]          # .../index.json
    if state["etag"] == version_url:
        return FetchResult([], unchanged=True)
    csv_url = AWS_BASE + version_url.replace("index.json", "index.csv")
    req = urllib.request.Request(csv_url, headers={"User-Agent": http.USER_AGENT})
    quotes = []
    with urllib.request.urlopen(req, timeout=300) as r:
        lines = io.TextIOWrapper(r, encoding="utf-8")
        for _ in range(5):          # metadata lines before the header
            next(lines)
        for row in csv.DictReader(lines):
            it = row.get("Instance Type")
            if it not in AWS_TYPES:
                continue
            if (row.get("Operating System") != "Linux"
                    or row.get("Tenancy") != "Shared" or row.get("Pre Installed S/W") != "NA"
                    or row.get("CapacityStatus") != "Used" or row.get("Unit") != "Hrs"):
                continue
            if row.get("TermType") == "OnDemand":
                tier = ON_DEMAND
            elif (row.get("TermType") == "Reserved" and row.get("PurchaseOption") == "No Upfront"
                  and row.get("OfferingClass") == "standard"):
                tier = {"1yr": RESERVED_1Y, "3yr": RESERVED_3Y}.get(row.get("LeaseContractLength"))
                if not tier:
                    continue
            else:
                continue
            gpu, n = AWS_TYPES[it]
            price = float(row["PricePerUnit"] or 0)
            if price > 0:
                quotes.append(Quote("aws", LISTED, gpu, tier, round(price / n, 4),
                                    gpus_per_unit=n, region=AWS_REGION, raw_name=it))
    return FetchResult(quotes, etag=version_url)


# --- Google Cloud Billing Catalog API (free API key) -------------------------
GCP_COMPUTE_SERVICE = "6F81-5844-456A"
GCP_REGION = os.environ.get("GCP_REGION", "us-central1")


def fetch_gcp(state) -> FetchResult:
    key = os.environ["GCP_API_KEY"]
    quotes = []
    token = ""
    for _ in range(20):
        url = (f"https://cloudbilling.googleapis.com/v1/services/{GCP_COMPUTE_SERVICE}/skus"
               f"?key={key}&pageSize=5000" + (f"&pageToken={token}" if token else ""))
        data = http.request(url).json()
        for sku in data.get("skus", []):
            desc = sku.get("description", "")
            if "GPU" not in desc or "Commitment" in desc or GCP_REGION not in sku.get("serviceRegions", []):
                continue
            from ..models import normalize_gpu
            gpu = normalize_gpu(desc)
            if not gpu:
                continue
            try:
                rate = sku["pricingInfo"][0]["pricingExpression"]["tieredRates"][-1]["unitPrice"]
            except (KeyError, IndexError):
                continue
            price = int(rate.get("units", 0)) + rate.get("nanos", 0) / 1e9
            tier = SPOT if ("Spot" in desc or "Preemptible" in desc) else ON_DEMAND
            if price > 0:
                # GPU-only price; the VM (vCPU/RAM) is billed separately on GCP.
                quotes.append(Quote("gcp", LISTED, gpu, tier, round(price, 4), gpus_per_unit=0,
                                    region=GCP_REGION, raw_name=desc + " (GPU only)"))
        token = data.get("nextPageToken")
        if not token:
            break
    return FetchResult(quotes)


# --- Oracle Cloud price list API (no auth) -------------------------------------
# Oracle's pricing page fills its prices in with JavaScript from this public API.
# Prices are already per GPU-hour. Part numbers are the ones the page uses.
ORACLE_URL = "https://apexapps.oracle.com/pls/apex/cetools/api/v1/products/?currencyCode=USD"
ORACLE_PARTS = {
    "B112140": "GB300",        # BM.GPU.GB300.4
    "B110979": "GB200",        # BM.GPU.GB200.4
    "B112237": "B300",
    "B110978": "B200",         # BM.GPU.B200.8
    "B110519": "H200",         # BM.GPU.H200.8
    "B98415": "H100 SXM",      # BM.GPU.H100.8
    "B95907": "A100 80GB",     # BM.GPU.A100-v2.8
    "B92740": "A100 40GB",     # BM.GPU4.8
    "B109479": "L40S",         # BM.GPU.L40S-NC.4
    "B112613": "RTX PRO 6000",
    "B109485": "MI300X",       # BM.GPU.MI300X.8
    "B111758": "MI355X",       # BM.GPU.MI355X.8
}


def parse_oracle(data: dict) -> list[Quote]:
    quotes = []
    for it in data.get("items", []):
        gpu = ORACLE_PARTS.get(it.get("partNumber"))
        if not gpu or not it.get("metricName", "").startswith("GPU Per Hour"):
            continue
        for loc in it.get("currencyCodeLocalizations", []):
            if loc.get("currencyCode") != "USD":
                continue
            for p in loc.get("prices", []):
                if p.get("model") == "PAY_AS_YOU_GO" and p.get("value"):
                    size = 4 if gpu in ("GB200", "GB300", "L40S") else 8   # bare-metal shape
                    quotes.append(Quote("oracle", LISTED, gpu, ON_DEMAND, round(float(p["value"]), 4),
                                        gpus_per_unit=size, raw_name=f"{it['partNumber']} {it.get('displayName', '')}"))
    return quotes


def fetch_oracle(state) -> FetchResult:
    data = http.request(ORACLE_URL).json()
    # lastUpdated changes only when Oracle edits its price list.
    version = data.get("lastUpdated")
    if version and state["etag"] == version:
        return FetchResult([], unchanged=True)
    quotes = parse_oracle(data)
    if not quotes:
        raise ValueError("oracle: no GPU part numbers found in price list")
    return FetchResult(quotes, etag=version)


SOURCES = [
    Source("azure", LISTED, DAY, fetch_azure),
    Source("aws", LISTED, DAY, fetch_aws),
    Source("gcp", LISTED, DAY, fetch_gcp, key_env="GCP_API_KEY"),
    Source("oracle", LISTED, DAY, fetch_oracle),
]
