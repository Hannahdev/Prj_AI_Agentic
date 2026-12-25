import os
import time
import requests
import pandas as pd
from dotenv import load_dotenv

# La clé vient de .env, hors du dépôt : jamais en dur dans un fichier versionné.
load_dotenv()
API_KEY = os.environ["OPENAQ_API_KEY"]
HEADERS = {"X-API-Key": API_KEY}
BASE_URL = "https://api.openaq.org/v3"

def fetch_location(loc_id):
    for attempt in range(3):
        try:
            resp = requests.get(f"{BASE_URL}/locations/{loc_id}", headers=HEADERS, timeout=45)
            if resp.status_code == 429:
                print("Limite de requêtes atteinte, pause de 60 s...")
                time.sleep(60)
                continue
            resp.raise_for_status()
            return resp.json()["results"][0]
        except requests.exceptions.RequestException as e:
            code = getattr(e.response, "status_code", None)
            print(f"Tentative {attempt + 1}/3 échouée ({type(e).__name__}, code={code})")
            time.sleep(5)
    return None

for loc_id in [7936, 2945078]:
    loc = fetch_location(loc_id)
    if not loc:
        print(f"=== LOCATION {loc_id} : échec ===\n")
        continue
    print(f"=== LOCATION {loc_id} : {loc.get('name')} ===")
    print("Fournisseur :", loc.get("provider"))
    print("Propriétaire :", loc.get("owner"))
    print("Instruments :", loc.get("instruments"))
    print("Licences :", loc.get("licenses"))
    print("Capteurs :")
    for s in loc.get("sensors", []):
        p = s.get("parameter", {})
        print(f"  - sensor_id={s['id']} | {p.get('name')} [{p.get('units')}]")
    print()

# 2. Calcul vérifiable de r avant et après retrait du pic isolé (28 oct. soir local / 29 oct. 03h UTC)
df = pd.read_csv("echantillon_1mois_pm25.csv", parse_dates=["datetime_utc"], index_col="datetime_utc")
valid = df.dropna()

r_brut = valid["pm25_ref"].corr(valid["pm25_air"])
valid_sans_pic = valid[valid["pm25_ref"] < 100]
r_clean = valid_sans_pic["pm25_ref"].corr(valid_sans_pic["pm25_air"])

print("=== CORRÉLATION SUR ÉCHANTILLON OCTOBRE 2025 ===")
print(f"r brut (n = {len(valid)} h)               : {r_brut:.4f}")
print(f"r hors pic isolé (n = {len(valid_sans_pic)} h) : {r_clean:.4f}")