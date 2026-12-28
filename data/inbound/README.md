# Partner batch drop folders

Scheduled batch ingestion (PartnerSync) reads partner files from one sub-folder per partner:

```
data/inbound/ACW/   Altamira Circuit Works  - daily CSV production events and summaries
data/inbound/KAG/   Kestrel Assembly Group  - (normally REST API; files also accepted)
data/inbound/NDS/   Nordhavn Device Systems - (normally webhooks; JSON files also accepted)
data/inbound/SPA/   Sundara Precision Assembly - JSON uploads
```

`.\scripts\setup.ps1` creates the folders. Drop a `.csv` or `.json` file into a partner folder and run

```powershell
.\.venv\Scripts\python.exe -m forgeops.cli batch-ingest --once
```

(or click **Run batch job now** on the *Partner Integrations* page). Each file is validated and ingested,
then **moved** - never deleted - to `processed/` or `failed/` next to it. The file name selects the record
type: `summary` -> production summary, `manifest` or `serial` -> serial manifest, `asn` or `shipment` ->
shipment notice; anything else is treated as production events.

The partner sub-folders are ignored by Git because they contain runtime data.
