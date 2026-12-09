"""LISTED sources with official machine-readable price lists. Fetched once a day."""
from __future__ import annotations

import csv
import io
import os
import urllib.parse
import urllib.request

from .. import http
from ..models import LISTED, ON_DEMAND, SPOT, Quote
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
}


def fetch_azure(state) -> FetchResult:
    skus = " or ".join(f"armSkuName eq '{s}'" for s in AZURE_SKUS)
    flt = (f"serviceName eq 'Virtual Machines' and priceType eq 'Consumption' "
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
            if not gpu or it.get("unitOfMeasure") != "1 Hour":
                continue
            tier = SPOT if "Spot" in it.get("skuName", "") else ON_DEMAND
            quotes.append(Quote("azure", LISTED, gpu, tier, round(it["retailPrice"] / n, 4),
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
    "g6e.xlarge": ("L40S", 1),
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
            if (row.get("TermType") != "OnDemand" or row.get("Operating System") != "Linux"
                    or row.get("Tenancy") != "Shared" or row.get("Pre Installed S/W") != "NA"
                    or row.get("CapacityStatus") != "Used"):
                continue
            gpu, n = AWS_TYPES[it]
            price = float(row["PricePerUnit"] or 0)
            if price > 0:
                quotes.append(Quote("aws", LISTED, gpu, ON_DEMAND, round(price / n, 4),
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
                quotes.append(Quote("gcp", LISTED, gpu, tier, round(price, 4),
                                    region=GCP_REGION, raw_name=desc + " (GPU only)"))
        token = data.get("nextPageToken")
        if not token:
            break
    return FetchResult(quotes)


SOURCES = [
    Source("azure", LISTED, DAY, fetch_azure),
    Source("aws", LISTED, DAY, fetch_aws),
    Source("gcp", LISTED, DAY, fetch_gcp, key_env="GCP_API_KEY"),
]
