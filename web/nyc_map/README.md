# NYC Housing Stability — Neighborhood Map (`web/nyc_map/`)

Standalone 5-borough NYC 2020 NTA choropleth map built from `data_nyc/` and `data_nyc_byod/` (zero external map/tile CDNs, works offline and on Cloud Run).

## Local Preview
```bash
python3 -m http.server 8080 --directory web/nyc_map
# Open http://localhost:8080
```

## Deploy to Google Cloud Run (from Cloud Shell)
```bash
gcloud run deploy a4i-nyc-neighborhood-map \
  --source web/nyc_map \
  --region=us-central1 \
  --min-instances=1 \
  --allow-unauthenticated
```
